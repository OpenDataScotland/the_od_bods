import copy
import re

from dateutil import parser
from bs4 import BeautifulSoup

from loguru import logger

try:
    from processor import Processor
except:
    from .processor import Processor


# ArcGIS item types that are parts of a portal rather than data.
# Types not listed here are kept, so any new type shows up rather than silently disappearing.
NON_DATA_ITEM_TYPES = {
    "Form",
    "Hub Initiative",
    "Hub Page",
    "Hub Site Application",
    "Image",
}


class ProcessorDCAT(Processor):
    def __init__(self):
        super().__init__(type="dcat")

    def get_datasets(self, owner, start_url, fname):
        logger.info("{}", start_url)
        datasets_collection = processor.get_json(start_url)
        if datasets_collection != "NULL":
            catalog_id = datasets_collection.get("@id", "")
            datasets_collection = datasets_collection["dcat:dataset"]

            logger.info("Found {} datasets", len(datasets_collection))

            prepped = []
            for dataset in datasets_collection:
                # DCAT-AP 3 feeds list the portal itself as one of its own datasets
                if catalog_id and dataset.get("dct:identifier") == catalog_id:
                    continue

                # Get keywords
                keywords = dataset.get("dcat:keyword", [])

                # A string is either a single keyword or, in DCAT-AP 3 feeds, a comma-separated list
                if type(keywords) is str:
                    keywords = [k.strip() for k in keywords.split(",") if k.strip()]

                # Get common metadata
                title = dataset.get("dct:title", "")
                owner = dataset.get("dct:publisher", "").get("foaf:name", "")
                original_dataset_link = dataset.get("@id", "")
                # In DCAT-AP 3 feeds @id is a bare item ID and the page URL is in dct:landingPage
                if not original_dataset_link.startswith("http"):
                    original_dataset_link = dataset.get("dct:landingPage", "")
                date_created = parser.parse(get_value(dataset.get("dct:issued", ""))).date()
                try:
                    date_modified = parser.parse(get_value(dataset.get("dct:modified", ""))).date()
                except (ValueError, TypeError):
                    date_modified = None
                tags = ";".join(map(str, keywords))

                # dct:identifier can be blank in DCAT-AP 3 feeds, but @id always contains the item ID
                metadata_url = dataset.get("dct:identifier") or dataset.get("@id", "")
                item = get_item(metadata_url)
                if item.get("type") in NON_DATA_ITEM_TYPES:
                    logger.info("Skipping non-data item ({}): {} {}", item["type"], title, original_dataset_link)
                    continue
                license = parse_license(item.get("licenseInfo", ""))  # TODO

                description = dataset.get("dct:description", "").strip("\u200b")

                dataset_resources = dataset.get("dcat:distribution") or []

                # A single distribution may be returned as an object rather than an array
                if isinstance(dataset_resources, dict):
                    dataset_resources = [dataset_resources]

                for resource in dataset_resources:
                    # ArcGIS Hub feeds can include empty strings in the distribution array
                    if not isinstance(resource, dict):
                        logger.warning(
                            "Skipping malformed distribution {!r} for dataset {}",
                            resource,
                            original_dataset_link,
                        )
                        continue

                    access_url = resource.get("dcat:accessURL", {})
                    resource_link = (
                        access_url.get("@id", "")
                        if isinstance(access_url, dict)
                        else access_url
                    )
                    file_name = resource.get("dct:description", "")
                    file_type = resource.get("dct:title", "")

                    # DCAT-AP 3 feeds list APIs as data services rather than distributions.
                    # Label them as the DCAT-AP 2 feeds do.
                    if resource.get("@type") == "dcat:DataService":
                        resource_link = resource.get("dcat:endpointURL", {}).get("@id", "")
                        if "/rest/services/" in resource_link:
                            file_name, file_type = "Esri REST", "ArcGIS GeoService"
                        else:
                            file_name, file_type = "Web Page", "URL"

                    # DCAT-AP 3 feeds also link to the item's arcgis.com page, which isn't data
                    if "arcgis.com/home/item.html" in resource_link:
                        continue

                    prepped_resource = [
                        title,
                        owner,
                        original_dataset_link,
                        resource_link,
                        file_name,
                        date_created,
                        date_modified,
                        "",  # TODO: size
                        "",  # TODO: size unit
                        file_type,
                        "",  # TODO: numrecords,
                        tags,
                        "",  # Manual tags
                        license,
                        description,
                    ]

                    prepped.append(prepped_resource)

            logger.info("{} lines for csv", len(prepped))
            processor.write_csv(fname, prepped)


def get_value(field):
    """Unwraps typed values, e.g. {"@value": "2024-01-01", "@type": "xsd:dateTime"}, used in DCAT-AP 3 feeds"""
    if isinstance(field, dict):
        return field.get("@value", "")
    return field


def get_item(metadata_url):
    """Fetches the ArcGIS item behind a dataset, which has its type and licence. Returns {} if unavailable"""
    item_id = re.search(r"[0-9a-f]{32}", metadata_url)
    if item_id is None:
        logger.warning("No ArcGIS item ID found in {!r}, so can't look up its type or licence", metadata_url)
        return {}

    item = processor.get_json(
        f"https://www.arcgis.com/sharing/rest/content/items/{item_id.group()}?f=json"
    )

    # get_json returns "NULL" if the request failed
    return item if isinstance(item, dict) else {}


# TODO: This probably needs refactored as part of a main license parsing function
def parse_license(license_info):
    if license_info in (None, ""):
        return ""

    # Strip HTML
    soup = BeautifulSoup(license_info)
    stripped_license_info = (
        soup.get_text().replace("\t", " ").replace("\r", " ").replace("\n", " ").replace('\xa0', ' ')
    )

    if stripped_license_info in (None, ""):
        return ""

    if any(
        s.lower() in stripped_license_info.lower()
        for s in (
            "Data is being released under Open Government Licence terms",
            "supplied under the Open Government Licence",
            "supplied under the Open Government License",
            "supplied under the Open Government License",
            "This dataset is available for use under the Open Government Licence",
            "This dataset is available under the terms of the UK Open Government Licence",
            "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3",
            "made available under the Open Government Licence",
            "you do have to adhere to the terms of the Open Government Licence",
            "We, Stirling Council, publish our mapping datasets under the Open Government Licence",
            "publish our mapping datasets under the Open Government Licence",
            "We use the Open Government Licence",
            "licensed under the Open Government Licence",            
            "covered by Open Government Licence",
            "See Licence at https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
            "See Open Government Licence at https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
            "agree to abide by the terms and conditions of the Open Government Licence 3.0",
            "for licence under an Open Government Licence (https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)",
            "released under the terms of the Open Government Licence (OGL) (v3)",
        )
    ):
        return "OGL3"

    if (
        stripped_license_info.lower().startswith("open government licence")
        or stripped_license_info.lower().startswith("open government license")
        or stripped_license_info.lower().startswith("uk open government licence")
        or stripped_license_info.lower().startswith("uk open government license")
    ):
        return "OGL3"

    if (
        "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3"
        in stripped_license_info.lower()
    ):
        return "OGL3"

    ogl2_url = "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/2/"
    if stripped_license_info.strip() == ogl2_url:
        return ogl2_url

    if stripped_license_info == "CC-BY-SA":
        return "https://creativecommons.org/licenses/by-sa/3.0/"

    logger.warning("UNKNOWN LICENSE: {}", stripped_license_info)

    return ""


processor = ProcessorDCAT()

if __name__ == "__main__":
    processor.process()
