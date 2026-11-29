import json

from ..run_report import RunReport, STATUS_EMPTY, STATUS_FAILED, STATUS_OK

HEADER = "Title,Owner,PageURL,AssetURL\n"


def write(path, content):
    path.write_text(content, encoding="utf-8")


def test_exception_is_isolated_and_recorded(tmp_path):
    report = RunReport(path=str(tmp_path / "run_report.json"))

    def broken():
        raise AttributeError("'str' object has no attribute 'get'")

    assert report.run_source("Glasgow", "dcat", str(tmp_path / "glasgow.csv"), broken) is False

    [source] = report.sources
    assert source["status"] == STATUS_FAILED
    assert source["error"] == "AttributeError: 'str' object has no attribute 'get'"


def test_missing_output_is_a_failure(tmp_path):
    report = RunReport(path=str(tmp_path / "run_report.json"))
    report.record_http_error("https://example.org", 503, "Service Unavailable")

    def unreachable():
        report.record_http_error("https://example.org/api", 503, "Service Unavailable")

    report.run_source("Example", "ckan", str(tmp_path / "missing.csv"), unreachable)

    [source] = report.sources
    assert source["status"] == STATUS_FAILED
    assert source["http_errors"] == 1
    assert "503 Service Unavailable" in source["error"]


def test_counts_records_and_datasets(tmp_path):
    output = tmp_path / "source.csv"
    report = RunReport(path=str(tmp_path / "run_report.json"))

    def harvest():
        write(
            output,
            HEADER
            + "A,Owner,https://example.org/a,https://example.org/a.csv\n"
            + "A,Owner,https://example.org/a,https://example.org/a.json\n"
            + 'B,Owner,https://example.org/b,"https://example.org/b.csv"\n',
        )

    assert report.run_source("Example", "ckan", str(output), harvest) is True
    [source] = report.sources
    assert source["status"] == STATUS_OK
    assert (source["records"], source["datasets"]) == (3, 2)


def test_header_only_output_is_empty(tmp_path):
    output = tmp_path / "source.csv"
    report = RunReport(path=str(tmp_path / "run_report.json"))
    report.run_source("Example", "dcat", str(output), write, output, HEADER)
    assert report.sources[0]["status"] == STATUS_EMPTY


def test_json_output_counts_resources(tmp_path):
    output = tmp_path / "source.json"
    report = RunReport(path=str(tmp_path / "run_report.json"))
    data = [{"title": "A", "resources": [{}, {}]}, {"title": "B", "resources": [{}]}]
    report.run_source("Example", "bespoke", str(output), write, output, json.dumps(data))
    assert (report.sources[0]["records"], report.sources[0]["datasets"]) == (3, 2)


def test_previous_records_are_carried_forward(tmp_path):
    report_path = tmp_path / "run_report.json"
    write(
        report_path,
        json.dumps({"sources": [{"name": "Example", "processor": "dcat", "status": "ok", "records": 40}]}),
    )
    output = tmp_path / "source.csv"
    report = RunReport(path=str(report_path))
    report.run_source("Example", "dcat", str(output), write, output, HEADER + "A,O,u,a\n")

    saved = report.save()
    assert saved["sources"][0]["previous_records"] == 40
    assert saved["summary"] == {
        "sources": 1,
        "succeeded": 1,
        "empty": 0,
        "failed": 0,
        "records": 1,
        "datasets": 1,
        "http_errors": 0,
    }
