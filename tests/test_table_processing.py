from equipment_ops_rag_platform.ingestion.tables import (
    ParsedTable,
    TableType,
    classify_table,
    expand_fault_code_table,
    merge_continued_tables,
)


def test_classify_fault_code_table_from_header_and_code_signal() -> None:
    table = ParsedTable(
        table_id="t1",
        headers=("故障码", "故障现象", "原因", "处理方法"),
        rows=(("E05", "过载", "负载过高", "降低负载"),),
        page_numbers=(10,),
    )

    assert classify_table(table) is TableType.fault_code


def test_classify_parameter_table_from_header_signal() -> None:
    table = ParsedTable(
        table_id="t2",
        headers=("参数", "值", "单位"),
        rows=(("额定电压", "380", "V"),),
        page_numbers=(12,),
    )

    assert classify_table(table) is TableType.parameter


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
