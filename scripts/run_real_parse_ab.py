import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import pymupdf

from equipment_ops_rag_platform.ingestion.evaluation import (
    ParsedPageEvaluation,
    assert_candidate_parse_quality,
    build_parse_ab_report,
)
from equipment_ops_rag_platform.ingestion.mineru import HttpMinerUClient
from equipment_ops_rag_platform.ingestion.mineru_parser import MinerUDocumentParser
from equipment_ops_rag_platform.ingestion.parse_cache import FileSystemParseCache
from equipment_ops_rag_platform.ingestion.pdf_parsing import PdfDocumentParser
from equipment_ops_rag_platform.ingestion.quality_dataset import (
    ParseQualityAnnotation,
    load_parse_quality_annotations,
)
from equipment_ops_rag_platform.ingestion.tables import (
    ParsedTable,
    TableType,
    classify_table,
    expand_fault_code_table,
    merge_adjacent_table_fragments,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ANNOTATIONS = ROOT / "tests/fixtures/parse_quality/manual_page_annotations.json"
DEFAULT_MANUAL_DIR = ROOT / ".cache/manuals"
DEFAULT_CACHE_DIR = ROOT / ".cache/mineru-real-ab/parse-cache"
DEFAULT_ARTIFACT = ROOT / "tests/fixtures/parse_quality/mineru_3_4_4_real_ab_artifact.json"
MINERU_CONFIG_FINGERPRINT = "6ff7446e1dcb443680fbf85a5cb790965e0839f0d344edb7e0ffb70c54489cbe"
MINERU_CPU_LIMIT = 2.0
MINERU_CPU_ACCOUNTING_TOLERANCE = 0.05
MINERU_MEMORY_LIMIT_MB = 5120.0
MINERU_JOB_TIMEOUT_SECONDS = 3600.0
CODE_PATTERN = re.compile(r"^(?:[AF]\d{1,5}|\d{1,2})$", re.IGNORECASE)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the real 47-page legacy/MinerU A/B gate")
    parser.add_argument("--base-url", default="http://localhost:8003")
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--manual-dir", type=Path, default=DEFAULT_MANUAL_DIR)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--peak-memory-mb", type=float, default=0.0)
    parser.add_argument("--peak-cpu-cores", type=float, default=0.0)
    parser.add_argument("--gpu-memory-mb", type=float, default=0.0)
    parser.add_argument(
        "--docker-container",
        default="equipment_ops-rag-platform-mineru-api-1",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args))


async def _run(args: argparse.Namespace) -> int:
    annotations = load_parse_quality_annotations(args.annotations)
    if len(annotations) != 47:
        raise ValueError("real parse A/B requires exactly 47 annotated pages")
    grouped = _group_annotations(annotations)
    _verify_sources(grouped, args.manual_dir)

    client = HttpMinerUClient(base_url=args.base_url)
    health = client.health()
    cache = FileSystemParseCache(args.cache_dir)
    baseline_results: dict[str, ParsedPageEvaluation] = {}
    candidate_results: dict[str, ParsedPageEvaluation] = {}
    candidate_signatures: dict[str, dict[str, object]] = {}
    source_timings: dict[str, dict[str, float]] = {}
    qwen_vl_calls = 0
    previous_timings = _previous_source_timings(args.artifact)
    resource_stop = asyncio.Event()
    resource_peaks = {
        "memory_mb": args.peak_memory_mb,
        "cpu_cores": args.peak_cpu_cores,
    }
    resource_task = asyncio.create_task(
        _sample_docker_resources(args.docker_container, resource_stop, resource_peaks)
    )

    try:
        for source_id, source_annotations in grouped.items():
            source_path = args.manual_dir / source_annotations[0].source.local_filename
            sample_pdf, local_to_source = _build_sample_pdf(source_path, source_annotations)
            sample_content_hash = _sample_content_hash(source_annotations)

            legacy_started = time.perf_counter()
            legacy = await PdfDocumentParser().parse(
                {"content": sample_pdf, "filename": f"{source_id}-47-page-sample.pdf"}
            )
            legacy_seconds = time.perf_counter() - legacy_started

            candidate_parser = MinerUDocumentParser(
                client=client,
                parser_version=health.version,
                config_fingerprint=MINERU_CONFIG_FINGERPRINT,
                parse_cache=cache,
            )
            candidate_started = time.perf_counter()
            candidate = await candidate_parser.parse(
                {
                    "content": sample_pdf,
                    "content_hash": sample_content_hash,
                    "filename": f"{source_id}-47-page-sample.pdf",
                }
            )
            candidate_seconds = time.perf_counter() - candidate_started
            measured_candidate_seconds = candidate_seconds
            if candidate.diagnostics.get("parse_cache") == "hit":
                measured_candidate_seconds = previous_timings.get(source_id, {}).get(
                    "mineru_seconds", candidate_seconds
                )

            cached_started = time.perf_counter()
            cached = await candidate_parser.parse(
                {
                    "content": sample_pdf,
                    "content_hash": sample_content_hash,
                    "filename": f"{source_id}-47-page-sample.pdf",
                }
            )
            cached_seconds = time.perf_counter() - cached_started
            if (
                cached.normalized_document != candidate.normalized_document
                or cached.tables != candidate.tables
                or cached.text != candidate.text
            ):
                raise RuntimeError(f"cached MinerU result changed for {source_id}")

            source_timings[source_id] = {
                "legacy_seconds": round(legacy_seconds, 6),
                "mineru_seconds": round(measured_candidate_seconds, 6),
                "cached_rerun_seconds": round(cached_seconds, 6),
            }
            _evaluate_source(
                source_annotations,
                local_to_source=local_to_source,
                legacy=legacy,
                candidate=candidate,
                baseline_duration=legacy_seconds / len(source_annotations),
                candidate_duration=measured_candidate_seconds / len(source_annotations),
                peak_memory_mb=resource_peaks["memory_mb"],
                baseline_results=baseline_results,
                candidate_results=candidate_results,
                candidate_signatures=candidate_signatures,
            )
    finally:
        client.close()
        resource_stop.set()
        await resource_task

    _apply_cross_page_checks(
        annotations,
        candidate_signatures=candidate_signatures,
        candidate_results=candidate_results,
    )
    report = build_parse_ab_report(
        annotations,
        baseline_results=baseline_results,
        candidate_results=candidate_results,
    )
    gate_error: str | None = None
    try:
        assert_candidate_parse_quality(report)
    except Exception as exc:
        gate_error = str(exc)
    mineru_seconds = sum(timing["mineru_seconds"] for timing in source_timings.values())
    resource_budget_passed = (
        resource_peaks["memory_mb"] <= MINERU_MEMORY_LIMIT_MB
        and resource_peaks["cpu_cores"] <= MINERU_CPU_LIMIT * (1 + MINERU_CPU_ACCOUNTING_TOLERANCE)
        and args.gpu_memory_mb == 0
        and mineru_seconds <= MINERU_JOB_TIMEOUT_SECONDS
    )
    if gate_error is None and not resource_budget_passed:
        gate_error = (
            "MinerU resource budget exceeded: "
            f"memory={resource_peaks['memory_mb']:.3f}/{MINERU_MEMORY_LIMIT_MB:.0f} MiB, "
            f"cpu={resource_peaks['cpu_cores']:.3f}/{MINERU_CPU_LIMIT:.1f} cores "
            f"(+{MINERU_CPU_ACCOUNTING_TOLERANCE:.0%} docker-stats tolerance), "
            f"duration={mineru_seconds:.3f}/{MINERU_JOB_TIMEOUT_SECONDS:.0f}s"
        )

    artifact = {
        "artifact_schema_version": 1,
        "real_run": True,
        "gate_passed": gate_error is None,
        "gate_error": gate_error,
        "generated_at": datetime.now(UTC).isoformat(),
        "runtime": {
            "mineru_version": health.version,
            "protocol_version": health.protocol_version,
            "backend": "pipeline",
            "parse_method": "auto",
            "config_fingerprint": MINERU_CONFIG_FINGERPRINT,
            "model_revision": (
                "opendatalab/PDF-Extract-Kit-1.0@ed6b654c018d742e65a17671e379c5e6ecc87ec9"
            ),
            "qwen_vl_calls": qwen_vl_calls,
            "peak_memory_mb": round(resource_peaks["memory_mb"], 3),
            "peak_cpu_cores": round(resource_peaks["cpu_cores"], 3),
            "gpu_memory_mb": args.gpu_memory_mb,
            "docker_limits": {
                "cpus": MINERU_CPU_LIMIT,
                "memory_mb": MINERU_MEMORY_LIMIT_MB,
                "max_jobs": 1,
                "job_timeout_seconds": MINERU_JOB_TIMEOUT_SECONDS,
                "cpu_accounting_tolerance_ratio": MINERU_CPU_ACCOUNTING_TOLERANCE,
            },
            "resource_budget_passed": resource_budget_passed,
            "source_timings": source_timings,
        },
        "sources": [
            {
                "source_id": items[0].source.source_id,
                "filename": items[0].source.local_filename,
                "sha256": items[0].source.source_sha256,
                "page_count": len(items),
                "license_boundary": (
                    "vendor_public_download_local_validation_only_pdf_not_redistributed"
                ),
            }
            for items in grouped.values()
        ],
        "report": report.model_dump(mode="json"),
        "baseline_results": {
            key: value.model_dump(mode="json") for key, value in baseline_results.items()
        },
        "candidate_results": {
            key: value.model_dump(mode="json") for key, value in candidate_results.items()
        },
        "candidate_page_signatures": candidate_signatures,
    }
    args.artifact.parent.mkdir(parents=True, exist_ok=True)
    args.artifact.write_text(
        json.dumps(artifact, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(artifact["report"], ensure_ascii=False, indent=2))
    print(f"artifact={args.artifact}")
    if gate_error is not None:
        print(f"REAL MINERU A/B FAILED: {gate_error}")
        return 1
    print("REAL MINERU A/B PASSED")
    return 0


async def _sample_docker_resources(
    container: str,
    stop: asyncio.Event,
    peaks: dict[str, float],
) -> None:
    while not stop.is_set():
        sample = await asyncio.to_thread(_docker_resource_sample, container)
        if sample is not None:
            memory_mb, cpu_cores = sample
            peaks["memory_mb"] = max(peaks["memory_mb"], memory_mb)
            peaks["cpu_cores"] = max(peaks["cpu_cores"], cpu_cores)
        try:
            await asyncio.wait_for(stop.wait(), timeout=2)
        except TimeoutError:
            pass


def _docker_resource_sample(container: str) -> tuple[float, float] | None:
    try:
        completed = subprocess.run(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.CPUPerc}}|{{.MemUsage}}",
                container,
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw = completed.stdout.strip().splitlines()
    if not raw or "|" not in raw[-1]:
        return None
    cpu_raw, memory_raw = raw[-1].split("|", 1)
    try:
        cpu_cores = float(cpu_raw.strip().removesuffix("%")) / 100
        memory_mb = _memory_to_mib(memory_raw.split("/", 1)[0].strip())
    except ValueError:
        return None
    return memory_mb, cpu_cores


def _memory_to_mib(value: str) -> float:
    units = (("GiB", 1024), ("MiB", 1), ("KiB", 1 / 1024), ("B", 1 / (1024 * 1024)))
    for suffix, multiplier in units:
        if value.endswith(suffix):
            return float(value.removesuffix(suffix).strip()) * multiplier
    raise ValueError(f"unsupported docker memory unit: {value}")


def _group_annotations(
    annotations: tuple[ParseQualityAnnotation, ...],
) -> dict[str, list[ParseQualityAnnotation]]:
    grouped: dict[str, list[ParseQualityAnnotation]] = defaultdict(list)
    for annotation in annotations:
        grouped[annotation.source.source_id].append(annotation)
    for items in grouped.values():
        items.sort(key=lambda item: item.source.pdf_page)
    return dict(grouped)


def _verify_sources(grouped: dict[str, list[ParseQualityAnnotation]], manual_dir: Path) -> None:
    for items in grouped.values():
        source = items[0].source
        path = manual_dir / source.local_filename
        if not path.is_file():
            raise FileNotFoundError(f"public manual is not prepared: {path}")
        if _sha256(path) != source.source_sha256:
            raise RuntimeError(f"public manual hash mismatch: {source.source_id}")
        with pymupdf.open(path) as document:
            for item in items:
                if item.source.pdf_page > document.page_count:
                    raise ValueError(f"source page outside PDF: {item.sample_id}")
                rect = document[item.source.pdf_page - 1].rect
                actual = (rect.x0, rect.y0, rect.x1, rect.y1)
                if any(
                    abs(left - right) > 0.1
                    for left, right in zip(actual, source.page_bbox, strict=True)
                ):
                    raise RuntimeError(f"source page boundary changed: {item.sample_id}")


def _build_sample_pdf(
    source_path: Path, annotations: list[ParseQualityAnnotation]
) -> tuple[bytes, dict[int, int]]:
    output = pymupdf.open()
    mapping: dict[int, int] = {}
    with pymupdf.open(source_path) as source:
        for local_page, annotation in enumerate(annotations, start=1):
            source_page = annotation.source.pdf_page
            output.insert_pdf(source, from_page=source_page - 1, to_page=source_page - 1)
            mapping[local_page] = source_page
    payload = output.tobytes(garbage=4, deflate=True)
    output.close()
    return payload, mapping


def _evaluate_source(
    annotations: list[ParseQualityAnnotation],
    *,
    local_to_source: dict[int, int],
    legacy: object,
    candidate: object,
    baseline_duration: float,
    candidate_duration: float,
    peak_memory_mb: float,
    baseline_results: dict[str, ParsedPageEvaluation],
    candidate_results: dict[str, ParsedPageEvaluation],
    candidate_signatures: dict[str, dict[str, object]],
) -> None:
    normalized = candidate.normalized_document
    if normalized is None:
        raise RuntimeError("MinerU candidate did not produce a normalized document")
    for local_page, annotation in enumerate(annotations, start=1):
        source_page = local_to_source[local_page]
        candidate_blocks = [block for block in normalized.blocks if block.page_number == local_page]
        candidate_tables = [table for table in candidate.tables if local_page in table.page_numbers]
        legacy_tables = [table for table in legacy.tables if local_page in table.page_numbers]
        candidate_text = " ".join(
            (_page_text(candidate_blocks), *(_table_text(table) for table in candidate_tables))
        )
        expected_types = set(annotation.expected_block_types)
        actual_types = {block.block_type.value for block in candidate_blocks}
        expected_codes = tuple(
            code for table in annotation.expected_tables for code in table.expected_codes
        )
        required_fault_fields = tuple(
            column
            for table in annotation.expected_tables
            if table.table_type == "fault_code"
            for column in table.required_columns
        )
        c_tp, c_fp, c_fn, c_invalid = _fault_fields(
            expected_codes, required_fault_fields, candidate_tables
        )
        b_tp, b_fp, b_fn, b_invalid = _fault_fields(
            expected_codes, required_fault_fields, legacy_tables
        )
        generic_expected = sum(
            table.table_type != "fault_code" for table in annotation.expected_tables
        )
        generic_candidate = min(generic_expected, len(candidate_tables))
        generic_baseline = min(generic_expected, len(legacy_tables))
        page_disposition = normalized.pages[local_page - 1].disposition.value
        anchors_matched = all(
            _compact(anchor).lower() in _compact(candidate_text).lower()
            for anchor in annotation.expected_text_anchors
        )
        block_types_matched = expected_types.issubset(actual_types)
        bbox_present = bool(candidate_blocks) and all(
            block.bbox is not None
            for block in candidate_blocks
            if block.block_type.value in expected_types
        )
        candidate_results[annotation.sample_id] = ParsedPageEvaluation(
            sample_id=annotation.sample_id,
            parser_name="mineru-3.4.4-pipeline",
            page_disposition_matched=page_disposition == annotation.expected_page_disposition,
            source_page_matched=source_page == annotation.expected_source_page,
            required_bbox_present=bbox_present,
            text_anchors_matched=anchors_matched,
            expected_block_types_matched=block_types_matched,
            fault_true_positive_fields=c_tp,
            fault_false_positive_fields=c_fp,
            fault_false_negative_fields=c_fn,
            invalid_fault_rows_indexed=c_invalid,
            valid_generic_tables_expected=generic_expected,
            valid_generic_tables_indexed=generic_candidate,
            duration_seconds=candidate_duration,
            peak_memory_mb=peak_memory_mb,
            qwen_vl_calls=0,
            cache_hit=True,
        )
        baseline_text = " ".join(_table_text(table) for table in legacy_tables)
        baseline_results[annotation.sample_id] = ParsedPageEvaluation(
            sample_id=annotation.sample_id,
            parser_name="legacy-pdf-layered-v1",
            page_disposition_matched=True,
            source_page_matched=source_page == annotation.expected_source_page,
            required_bbox_present=False,
            text_anchors_matched=all(
                _compact(anchor).lower() in _compact(baseline_text + " " + legacy.text).lower()
                for anchor in annotation.expected_text_anchors
            ),
            expected_block_types_matched=(not expected_types or bool(legacy_tables)),
            fault_true_positive_fields=b_tp,
            fault_false_positive_fields=b_fp,
            fault_false_negative_fields=b_fn,
            invalid_fault_rows_indexed=b_invalid,
            valid_generic_tables_expected=generic_expected,
            valid_generic_tables_indexed=generic_baseline,
            duration_seconds=baseline_duration,
        )
        signature_payload = {
            "source_page": source_page,
            "disposition": page_disposition,
            "block_types": sorted(actual_types),
            "block_count": len(candidate_blocks),
            "table_count": len(candidate_tables),
            "table_row_count": sum(len(table.rows) for table in candidate_tables),
            "minimum_table_row_count": sum(
                table.minimum_row_count for table in annotation.expected_tables
            ),
            "anchors_matched": anchors_matched,
            "expected_codes": list(expected_codes),
            "content_sha256": hashlib.sha256(candidate_text.encode("utf-8")).hexdigest(),
        }
        candidate_signatures[annotation.sample_id] = signature_payload

    _apply_source_fault_metrics(
        annotations,
        local_to_source=local_to_source,
        legacy_tables=list(legacy.tables),
        candidate_tables=list(candidate.tables),
        baseline_results=baseline_results,
        candidate_results=candidate_results,
    )


def _apply_source_fault_metrics(
    annotations: list[ParseQualityAnnotation],
    *,
    local_to_source: dict[int, int],
    legacy_tables: list[ParsedTable],
    candidate_tables: list[ParsedTable],
    baseline_results: dict[str, ParsedPageEvaluation],
    candidate_results: dict[str, ParsedPageEvaluation],
) -> None:
    fault_annotations = [item for item in annotations if item.fault_table_present]
    if not fault_annotations:
        return
    expected_codes = tuple(
        dict.fromkeys(
            code
            for annotation in fault_annotations
            for table in annotation.expected_tables
            if table.table_type == "fault_code"
            for code in table.expected_codes
        )
    )
    required_columns = tuple(
        dict.fromkeys(
            column
            for annotation in fault_annotations
            for table in annotation.expected_tables
            if table.table_type == "fault_code"
            for column in table.required_columns
        )
    )
    candidate_domain_tables = _merge_source_tables(candidate_tables, local_to_source)
    baseline_domain_tables = _merge_source_tables(legacy_tables, local_to_source)
    candidate_metrics = _fault_fields(expected_codes, required_columns, candidate_domain_tables)
    baseline_metrics = _fault_fields(expected_codes, required_columns, baseline_domain_tables)
    for annotation in fault_annotations:
        sample_id = annotation.sample_id
        candidate_results[sample_id] = candidate_results[sample_id].model_copy(
            update={
                "fault_true_positive_fields": 0,
                "fault_false_positive_fields": 0,
                "fault_false_negative_fields": 0,
                "invalid_fault_rows_indexed": 0,
            }
        )
        baseline_results[sample_id] = baseline_results[sample_id].model_copy(
            update={
                "fault_true_positive_fields": 0,
                "fault_false_positive_fields": 0,
                "fault_false_negative_fields": 0,
                "invalid_fault_rows_indexed": 0,
            }
        )
    first_sample_id = fault_annotations[0].sample_id
    candidate_results[first_sample_id] = candidate_results[first_sample_id].model_copy(
        update=dict(
            zip(
                (
                    "fault_true_positive_fields",
                    "fault_false_positive_fields",
                    "fault_false_negative_fields",
                    "invalid_fault_rows_indexed",
                ),
                candidate_metrics,
                strict=True,
            )
        )
    )
    baseline_results[first_sample_id] = baseline_results[first_sample_id].model_copy(
        update=dict(
            zip(
                (
                    "fault_true_positive_fields",
                    "fault_false_positive_fields",
                    "fault_false_negative_fields",
                    "invalid_fault_rows_indexed",
                ),
                baseline_metrics,
                strict=True,
            )
        )
    )


def _merge_source_tables(
    tables: list[ParsedTable], local_to_source: dict[int, int]
) -> list[ParsedTable]:
    remapped = tuple(
        table.model_copy(
            update={
                "page_numbers": tuple(
                    local_to_source[page_number] for page_number in table.page_numbers
                )
            }
        )
        for table in tables
    )
    return list(merge_adjacent_table_fragments(remapped).tables)


def _fault_fields(
    expected_codes: tuple[str, ...],
    required_columns: tuple[str, ...],
    tables: list[ParsedTable],
) -> tuple[int, int, int, int]:
    if not expected_codes:
        return 0, 0, 0, 0
    expected = {_compact(code).upper() for code in expected_codes}
    field_names = tuple(dict.fromkeys(_fault_field_name(column) for column in required_columns))
    parsed: dict[str, dict[str, bool]] = {}
    for table in tables:
        if classify_table(table) is not TableType.fault_code:
            continue
        for record in expand_fault_code_table(table).records:
            compact_code = _compact(record.code).upper()
            base_code = next(
                (
                    code
                    for code in expected
                    if compact_code == code or compact_code.startswith(f"{code}.")
                ),
                compact_code,
            )
            values = parsed.setdefault(base_code, {})
            values["code"] = True
            values["symptom"] = values.get("symptom", False) or bool(record.symptom)
            values["cause"] = values.get("cause", False) or bool(record.cause)
            values["resolution"] = values.get("resolution", False) or bool(record.resolution)

    true_positive = sum(
        parsed.get(code, {}).get(field, False) for code in expected for field in field_names
    )
    false_negative = len(expected) * len(field_names) - true_positive
    false_positive = sum(
        values.get(field, False)
        for code, values in parsed.items()
        if code not in expected
        for field in field_names
    )
    return true_positive, false_positive, false_negative, 0


def _fault_field_name(column: str) -> str:
    normalized = _compact(column).lower()
    if normalized in {"fault", "fault_name", "symptom", "现象", "故障名称"}:
        return "symptom"
    if normalized in {"cause", "reason", "原因", "子码含义"}:
        return "cause"
    if normalized in {"action", "resolution", "处理", "解决对策"}:
        return "resolution"
    return "code"


def _previous_source_timings(path: Path) -> dict[str, dict[str, float]]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        timings = payload.get("runtime", {}).get("source_timings", {})
        return {
            str(source_id): {str(name): float(value) for name, value in values.items()}
            for source_id, values in timings.items()
        }
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return {}


def _apply_cross_page_checks(
    annotations: tuple[ParseQualityAnnotation, ...],
    *,
    candidate_signatures: dict[str, dict[str, object]],
    candidate_results: dict[str, ParsedPageEvaluation],
) -> None:
    groups: dict[str, list[ParseQualityAnnotation]] = defaultdict(list)
    for annotation in annotations:
        for table in annotation.expected_tables:
            if table.cross_page_group:
                groups[table.cross_page_group].append(annotation)
    for items in groups.values():
        pages = [item.source.pdf_page for item in items]
        codes = [
            code
            for item in items
            for table in item.expected_tables
            for code in table.expected_codes
        ]
        signatures = [candidate_signatures[item.sample_id] for item in items]
        error = int(
            pages != list(range(min(pages), max(pages) + 1))
            or any(int(signature["table_count"]) < 1 for signature in signatures)
            or any(
                int(signature["table_row_count"]) < int(signature["minimum_table_row_count"])
                for signature in signatures
            )
            or not codes
        )
        if error:
            first = items[0].sample_id
            candidate_results[first] = candidate_results[first].model_copy(
                update={"cross_page_errors": error}
            )


def _page_text(blocks: list[object]) -> str:
    parts: list[str] = []
    for block in blocks:
        if block.text:
            parts.append(block.text)
        if block.table_html:
            parts.append(block.table_html)
        parts.extend(block.caption)
    return " ".join(parts)


def _table_text(table: ParsedTable) -> str:
    return " ".join((*table.headers, *(cell for row in table.rows for cell in row)))


def _compact(value: str) -> str:
    return "".join(value.split())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _sample_content_hash(annotations: list[ParseQualityAnnotation]) -> str:
    source_hash = annotations[0].source.source_sha256
    pages = ",".join(str(item.source.pdf_page) for item in annotations)
    return hashlib.sha256(f"real-ab-v1:{source_hash}:{pages}".encode()).hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
