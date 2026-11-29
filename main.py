import sys
from loguru import logger
import utilities
from run_report import report as run_report
import arcgis
import usmart
import ckan
import dcat
import east_ayrshire_scraper
import moray_council_scraper
import nls_scraper
import sqa_scraper
import scottish_parliament

if __name__ == "__main__":
    logger.add("pipeline_{time}.log", level="INFO", retention=5)

    DATASET_PATHS = [
        "data/arcgis/",
        "data/ckan/",
        "data/dcat/",
        "data/scraped-results/",
        # "data/USMART/",
        "data/bespoke_ScottishParliament/",
    ]
    FILES_TO_DELETE = [
        "data/merged_output.json",
        "data/merged_output_untidy.json",
        "data/merged_output.json",
        "log.json",
        "log.md",
    ]

    logger.info("Clearing folders")
    for path in DATASET_PATHS:
        logger.info(f"Clearing {path}")
        utilities.clear_folder(path)
    logger.info("Clearing outputs and logs")
    for file in FILES_TO_DELETE:
        logger.info(f"Deleting {file}")
        utilities.safe_delete_file(file)

    logger.info("Set up log files")
    utilities.init_logs()

    logger.info("Running ArcGIS scraper")
    arcgis.processor.process()

    # logger.info("Running USMART scraper")
    # usmart.processor.process()

    logger.info("Running CKAN scraper")
    ckan.processor.process()

    logger.info("Running DCAT scraper")
    dcat.processor.process()

    # Static scrapers each write a single CSV. Run them in isolation so one failing site doesn't stop the others.
    STATIC_SCRAPERS = [
        ("East Ayrshire Council", east_ayrshire_scraper.main, "data/scraped-results/output_east_ayrshire.csv"),
        ("Moray Council", moray_council_scraper.main, "data/scraped-results/output_moray.csv"),
        ("National Library of Scotland", nls_scraper.main, "data/scraped-results/output_nls.csv"),
        ("SQA", sqa_scraper.main, "data/scraped-results/output_sqa.csv"),
    ]
    for name, scraper, output_path in STATIC_SCRAPERS:
        logger.info("Running {} static scraper", name)
        run_report.run_source(name, "scraper", output_path, scraper)

    logger.info("Running Scottish Parliament scraper")
    scottish_parliament.processor.process("json")

    logger.info("Scraping complete")

    report = run_report.save()
    summary = report["summary"]
    logger.info(
        "{} of {} sources succeeded, {} empty, {} failed. {} records harvested",
        summary["succeeded"],
        summary["sources"],
        summary["empty"],
        summary["failed"],
        summary["records"],
    )
    for source in run_report.failed_sources:
        logger.error("FAILED: {} ({}): {}", source["name"], source["processor"], source["error"])

    # Don't go on to merge and export if nothing was harvested, as that would empty the site
    if summary["records"] == 0:
        logger.error("No records were harvested from any source. Stopping before merge and export.")
        sys.exit(1)
