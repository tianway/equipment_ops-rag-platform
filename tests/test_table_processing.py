import pytest

from equipment_ops_rag_platform.ingestion.normalization import (
    BoundingBox,
    NormalizedBlock,
    NormalizedBlockType,
)
from equipment_ops_rag_platform.ingestion.tables import (
    ParsedTable,
    TableType,
    classify_table,
    expand_fault_code_table,
    expand_parameter_table,
    merge_adjacent_table_fragments,
    merge_continued_tables,
    parse_mineru_table_block,
)


def test_classify_fault_code_table_from_header_and_code_signal() -> None:
    table = ParsedTable(
        table_id="t1",
        headers=("故障码", "故障现象", "原因", "处理方法"),
        rows=(("E05", "过载", "负载过高", "降低负载"),),
        page_numbers=(10,),
    )

    assert classify_table(table) is TableType.fault_code


def test_expand_fault_table_with_code_and_name_in_same_chinese_cell() -> None:
    table = ParsedTable(
        table_id="siemens-faults",
        headers=("故障", "原因", "处理"),
        rows=(("F2过电压", "电源电压过高", "检查电源电压"),),
        page_numbers=(383,),
    )

    assert classify_table(table) is TableType.fault_code
    records = expand_fault_code_table(table).records
    assert [(item.code, item.symptom, item.cause, item.resolution) for item in records] == [
        ("F2", "过电压", "电源电压过高", "检查电源电压")
    ]


def test_expand_fault_table_combines_main_code_and_subcode() -> None:
    table = ParsedTable(
        table_id="boneng-faults",
        headers=("序号", "故障名称", "故障子码", "子码含义", "解决对策"),
        rows=(("1", "过流", "2", "过流2", "检查动力线"),),
        page_numbers=(14,),
    )

    assert classify_table(table) is TableType.fault_code
    records = expand_fault_code_table(table).records
    assert [(item.code, item.symptom, item.cause, item.resolution) for item in records] == [
        ("1.2", "过流", "过流2", "检查动力线")
    ]


def test_classify_parameter_table_from_header_signal() -> None:
    table = ParsedTable(
        table_id="t2",
        headers=("参数", "值", "单位"),
        rows=(("额定电压", "380", "V"),),
        page_numbers=(12,),
    )

    assert classify_table(table) is TableType.parameter


def test_classify_generic_table_as_unknown_baseline() -> None:
    table = ParsedTable(
        table_id="t3",
        headers=("部件", "维护周期", "备注"),
        rows=(("风扇", "12 个月", "停机后清洁"),),
        page_numbers=(13,),
    )

    assert classify_table(table) is TableType.unknown


def test_merge_continued_tables_removes_duplicate_header_and_merges_split_row() -> None:
    first = ParsedTable(
        table_id="faults",
        headers=("Code", "Symptom", "Cause", "Resolution"),
        rows=(("E05", "Overload", "Load too high", ""),),
        page_numbers=(1,),
    )
    second = ParsedTable(
        table_id="faults",
        headers=("Code", "Symptom", "Cause", "Resolution"),
        rows=(
            ("Code", "Symptom", "Cause", "Resolution"),
            ("", "", "", "Reduce load and reset"),
            ("E06", "Overheat", "Fan blocked", "Clean fan"),
        ),
        page_numbers=(2,),
    )

    merged = merge_continued_tables((first, second))

    assert merged.page_numbers == (1, 2)
    assert merged.rows == (
        ("E05", "Overload", "Load too high", "Reduce load and reset"),
        ("E06", "Overheat", "Fan blocked", "Clean fan"),
    )


def test_limited_merge_joins_named_chinese_continuation_row() -> None:
    first = ParsedTable(
        table_id="faults-p1",
        headers=("故障", "原因", "处理"),
        rows=(("F52变频器软件故障", "读取信息失败", "说明"),),
        page_numbers=(387,),
        section_path=("故障与报警",),
    )
    second = ParsedTable(
        table_id="faults-p2",
        headers=("故障", "原因", "处理"),
        rows=(("F52（接上）", "CRC 故障", "重新上电"),),
        page_numbers=(388,),
        section_path=("故障与报警",),
    )

    merged = merge_adjacent_table_fragments((first, second))

    assert merged.parse_issues == ()
    assert merged.tables[0].page_numbers == (387, 388)
    assert merged.tables[0].rows == (
        (
            "F52变频器软件故障",
            "读取信息失败 CRC 故障",
            "说明 重新上电",
        ),
    )


def test_limited_merge_joins_split_fault_name_before_named_continuation() -> None:
    first = ParsedTable(
        table_id="faults-p1",
        headers=("故障", "原因", "处理"),
        rows=(
            ("F52", "读取信息失败", "说明"),
            ("变频器软件故障", "", "读取变频器标识故障"),
        ),
        page_numbers=(387,),
        section_path=("故障与报警",),
    )
    second = ParsedTable(
        table_id="faults-p2",
        headers=("故障", "原因", "处理"),
        rows=(("F52（接上）", "", "重新上电"),),
        page_numbers=(388,),
        section_path=("故障与报警",),
    )

    merged = merge_adjacent_table_fragments((first, second))
    expansion = expand_fault_code_table(merged.tables[0])

    assert expansion.isolated_rows == ()
    assert len(expansion.records) == 1
    assert expansion.records[0].code == "F52"
    assert expansion.records[0].symptom == "变频器软件故障"
    assert expansion.records[0].resolution == "说明 读取变频器标识故障 重新上电"


def test_limited_merge_joins_adjacent_rowspan_fault_continuations() -> None:
    table = ParsedTable(
        table_id="faults",
        headers=("故障", "原因", "处理"),
        rows=(
            ("F11电机过热", "电机过载", "检查负载"),
            ("F11电机过热", "低频运行", "检查温度"),
            ("F12变频器过热", "冷却不足", "检查风扇"),
        ),
        page_numbers=(390,),
        section_path=("故障与报警",),
    )

    merged = merge_adjacent_table_fragments((table,)).tables[0]
    expansion = expand_fault_code_table(merged)

    assert [record.code for record in expansion.records] == ["F11", "F12"]
    assert expansion.records[0].cause == "电机过载 低频运行"
    assert expansion.records[0].resolution == "检查负载 检查温度"


def test_expand_fault_code_table_isolates_invalid_rows() -> None:
    table = ParsedTable(
        table_id="faults",
        headers=("Code", "Symptom", "Cause", "Resolution"),
        rows=(
            ("E05", "Overload", "Load too high", "Reduce load"),
            ("note", "Header noise", "", ""),
            ("E06", "", "", ""),
        ),
        page_numbers=(3,),
    )

    result = expand_fault_code_table(table)

    assert [record.code for record in result.records] == ["E05"]
    assert [row.reason for row in result.isolated_rows] == [
        "invalid_code",
        "missing_content",
    ]


def test_parse_mineru_html_preserves_source_caption_and_spans() -> None:
    result = parse_mineru_table_block(
        _table_block(
            "<table><tr><th>故障码</th><th>处理</th></tr>"
            "<tr><td rowspan='2'>E01</td><td>检查负载</td></tr>"
            "<tr><td>复位报警</td></tr></table>"
        )
    )

    assert result.parse_issues == ()
    assert result.table is not None
    assert result.table.headers == ("故障码", "处理")
    assert result.table.rows == (("E01", "检查负载"), ("E01", "复位报警"))
    assert result.table.caption == ("故障处理表",)
    assert result.table.page_numbers == (5,)
    assert result.table.bounding_boxes == ((1.0, 2.0, 3.0, 4.0),)
    assert result.table.source_block_ids == ("block-1",)


def test_parse_mineru_html_folds_unnamed_trailing_column_into_last_field() -> None:
    result = parse_mineru_table_block(
        _table_block(
            "<table><tr><th>故障</th><th>原因</th><th>处理</th><th></th></tr>"
            "<tr><td>F52（接上）</td><td></td><td>重新</td><td>上电</td></tr></table>"
        )
    )

    assert result.table is not None
    assert result.table.headers == ("故障", "原因", "处理")
    assert result.table.rows == (("F52（接上）", "", "重新 上电"),)


def test_classification_does_not_guess_fault_table_without_code_rows() -> None:
    table = ParsedTable(
        table_id="uncertain",
        headers=("故障码", "处理方法"),
        rows=(("说明", "联系服务人员"),),
        page_numbers=(2,),
    )

    assert classify_table(table) is TableType.unknown


def test_parameter_expansion_keeps_each_row_fields_together() -> None:
    table = ParsedTable(
        table_id="parameters",
        headers=("参数", "设定值", "单位", "说明"),
        rows=(("P001", "10", "Hz", "最低频率"), ("P002", "50", "Hz", "最高频率")),
        page_numbers=(7,),
    )

    result = expand_parameter_table(table)

    assert [(record.name, record.value, record.description) for record in result.records] == [
        ("P001", "10", "最低频率"),
        ("P002", "50", "最高频率"),
    ]


def test_limited_merge_reports_section_conflict_and_keeps_fragments() -> None:
    first = ParsedTable(
        table_id="faults",
        headers=("故障码", "处理"),
        rows=(("E01", "检查负载"),),
        page_numbers=(10,),
        section_path=("诊断",),
    )
    second = ParsedTable(
        table_id="faults",
        headers=("故障码", "处理"),
        rows=(("E02", "检查接线"),),
        page_numbers=(11,),
        section_path=("维护",),
    )

    result = merge_adjacent_table_fragments((first, second))

    assert len(result.tables) == 2
    assert [issue.code for issue in result.parse_issues] == ["table_section_conflict"]
    assert result.parse_issues[0].retriable is True


@pytest.mark.parametrize(
    ("headers", "first_row", "second_row"),
    [
        (("故障码", "处理"), ("E01", "检查负载"), ("E02", "检查接线")),
        (("参数", "值"), ("P001", "10"), ("P002", "50")),
        (("部件", "周期"), ("风扇", "12月"), ("滤网", "6月")),
        (("Code", "Action"), ("F01", "Reset"), ("F02", "Inspect")),
    ],
)
def test_four_cross_page_table_groups_merge_without_lost_rows(
    headers: tuple[str, ...],
    first_row: tuple[str, ...],
    second_row: tuple[str, ...],
) -> None:
    fragments = (
        ParsedTable(
            table_id="continued",
            headers=headers,
            rows=(first_row,),
            page_numbers=(20,),
            section_path=("附录",),
        ),
        ParsedTable(
            table_id="continued",
            headers=headers,
            rows=(headers, second_row),
            page_numbers=(21,),
            section_path=("附录",),
        ),
    )

    merged = merge_adjacent_table_fragments(fragments)

    assert merged.parse_issues == ()
    assert merged.tables[0].rows == (first_row, second_row)


def _table_block(table_html: str) -> NormalizedBlock:
    return NormalizedBlock(
        block_id="block-1",
        block_type=NormalizedBlockType.table,
        page_number=5,
        bbox=BoundingBox(x0=1, y0=2, x1=3, y1=4),
        source_order=2,
        table_html=table_html,
        caption=("故障处理表",),
        section_path=("诊断",),
        table_id="table-1",
        parser_backend="mineru-pipeline",
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )
