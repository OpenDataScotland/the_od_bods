"""
Records the outcome of each harvesting source so that one failing source does not
stop the rest of the pipeline, and so the run can be summarised afterwards
(e.g. in the GitHub job summary and Slack).

The report is written to data/run_report.json. Because data/ is committed back to
the repo after each run, the previous run's report is available at the start of the
next run and is used to show week-on-week changes per source.
"""

import csv
import json
import os
import time
import traceback
from datetime import datetime, timezone

from loguru import logger

REPORT_PATH = os.path.join("data", "run_report.json")

STATUS_OK = "ok"
STATUS_EMPTY = "empty"
STATUS_FAILED = "failed"


class RunReport:
    def __init__(self, path=REPORT_PATH):
        self.path = path
        self.started_at = datetime.now(timezone.utc)
        self.sources = []
        self.http_errors = []
        self.previous = self._load_previous()

    def _load_previous(self):
        """Returns {source key: records} from the previous run's report, if there is one"""
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                previous = json.load(f)
            return {
                self._key(s["processor"], s["name"]): s.get("records")
                for s in previous.get("sources", [])
                if s.get("status") != STATUS_FAILED
            }
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, TypeError) as e:
            logger.warning("Could not read previous run report {}: {}", self.path, e)
            return {}

    @staticmethod
    def _key(processor, name):
        return f"{processor}:{name}"

    def record_http_error(self, url, error_code, error_reason):
        self.http_errors.append({"url": url, "error_code": error_code, "error_reason": error_reason})

    def run_source(self, name, processor, output_path, fn, *args, **kwargs):
        """
        Runs a single source, catching any exception so the pipeline can carry on.

        Arguments:
            name: Human readable source name, e.g. "Glasgow City Council"
            processor: Processor/scraper type, e.g. "dcat"
            output_path: The file the source is expected to write
            fn: The function that harvests the source

        Returns:
            True if the source produced output without raising, otherwise False
        """
        started = time.monotonic()
        http_errors_before = len(self.http_errors)
        status = STATUS_OK
        error = None

        try:
            fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 - deliberately isolating each source
            # Plain traceback rather than logger.exception, which dumps every local variable
            logger.error("Source {} ({}) raised an exception:\n{}", name, processor, traceback.format_exc())
            status = STATUS_FAILED
            error = f"{type(e).__name__}: {e}"

        records, datasets = count_output(output_path)

        if status == STATUS_OK:
            if records is None:
                status = STATUS_FAILED
                error = "No output produced (source may be unreachable)"
            elif records == 0:
                status = STATUS_EMPTY

        http_errors = len(self.http_errors) - http_errors_before
        if status == STATUS_FAILED and error and http_errors and error.startswith("No output"):
            last = self.http_errors[-1]
            error = f"{error}. Last HTTP error: {last['error_code']} {last['error_reason']}".strip()

        result = {
            "name": name,
            "processor": processor,
            "status": status,
            "records": records or 0,
            "datasets": datasets or 0,
            "previous_records": self.previous.get(self._key(processor, name)),
            "http_errors": http_errors,
            "duration_seconds": round(time.monotonic() - started, 1),
            "error": error,
        }
        self.sources.append(result)

        if status == STATUS_FAILED:
            logger.error("Source {} ({}) failed: {}", name, processor, error)
        else:
            logger.info(
                "Source {} ({}) finished: {} records, {} datasets",
                name,
                processor,
                result["records"],
                result["datasets"],
            )

        return status != STATUS_FAILED

    @property
    def total_records(self):
        return sum(s["records"] for s in self.sources)

    @property
    def failed_sources(self):
        return [s for s in self.sources if s["status"] == STATUS_FAILED]

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        report = {
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "summary": {
                "sources": len(self.sources),
                "succeeded": sum(1 for s in self.sources if s["status"] == STATUS_OK),
                "empty": sum(1 for s in self.sources if s["status"] == STATUS_EMPTY),
                "failed": len(self.failed_sources),
                "records": self.total_records,
                "datasets": sum(s["datasets"] for s in self.sources),
                "http_errors": len(self.http_errors),
            },
            "sources": self.sources,
            "http_errors": self.http_errors,
        }
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        logger.info("Run report written to {}", self.path)
        return report


def count_output(path):
    """
    Counts the resource records and unique datasets in a source's output file.

    Returns:
        (records, datasets), or (None, None) if the file does not exist or cannot be read
    """
    if not os.path.exists(path):
        return None, None

    try:
        if path.endswith(".json"):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                return 0, 0
            records = sum(len(d.get("resources") or []) or 1 for d in data if isinstance(d, dict))
            return records, len(data)

        with open(path, "r", newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        datasets = {(r.get("PageURL") or "", r.get("Title") or "") for r in rows}
        return len(rows), len(datasets)
    except (OSError, ValueError, csv.Error) as e:
        logger.warning("Could not count output in {}: {}", path, e)
        return None, None


# Shared instance used across the pipeline
report = RunReport()
