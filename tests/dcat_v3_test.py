"""Tests that DCAT-AP 3 feeds (e.g. Renfrewshire) are read the same way as DCAT-AP 2 feeds"""
import csv
import json

import pytest

from .. import dcat

GUID = "805b7050bcfd4154a6a15f533eae7a52"
PORTAL = "https://data-ren.opendata.arcgis.com"
ITEM_PAGE = "https://www.arcgis.com/home/item.html?id="
REST_URL = "https://services2.arcgis.com/abc/arcgis/rest/services/LDP/FeatureServer/10"


def make_dataset(**overrides):
    dataset = {
        "@id": f"{GUID}_10",
        "dct:identifier": "",
        "dct:landingPage": f"{PORTAL}/datasets/{GUID}_10",
        "dct:title": "Places LDP2",
        "dct:description": "Places",
        "dcat:keyword": "LDP,Planning",
        "dct:publisher": {"foaf:name": "Renfrewshire Council"},
        "dct:issued": {"@value": "2021-12-01T08:21:47", "@type": "xsd:dateTime"},
        "dct:modified": {"@value": "2022-05-03T14:09:55.000Z", "@type": "xsd:dateTime"},
        "dcat:distribution": [
            {"@type": "dcat:Distribution", "dcat:accessURL": {"@id": f"{ITEM_PAGE}{GUID}"}},
            {
                "@type": "dcat:DataService",
                "dcat:endpointURL": {"@id": REST_URL},
                "dct:title": "ArcGIS REST service",
            },
            {
                "@type": "dcat:Distribution",
                "dcat:accessURL": {"@id": f"{PORTAL}/download.csv"},
                "dct:description": "CSV",
                "dct:title": "CSV",
            },
        ],
    }
    dataset.update(overrides)
    return dataset


@pytest.fixture
def harvest(tmp_path, monkeypatch):
    item_urls = []

    def run(datasets, item_type="Feature Service"):
        def fake_get_item(url):
            item_urls.append(url)
            return {"type": item_type, "licenseInfo": "Open Government Licence"}

        monkeypatch.setattr(dcat, "get_item", fake_get_item)
        feed = {"@id": f"{ITEM_PAGE}portal", "dcat:dataset": datasets}
        monkeypatch.setattr(dcat.processor, "get_json", lambda url: json.loads(json.dumps(feed)))
        output = tmp_path / "out.csv"
        dcat.processor.get_datasets("owner", "https://example.org", str(output))
        with open(output, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f)), item_urls

    return run


def test_v3_dataset(harvest):
    rows, item_urls = harvest([make_dataset()])

    assert [(r["AssetURL"], r["FileName"], r["FileType"]) for r in rows] == [
        (REST_URL, "Esri REST", "ArcGIS GeoService"),
        (f"{PORTAL}/download.csv", "CSV", "CSV"),
    ]
    assert rows[0]["PageURL"] == f"{PORTAL}/datasets/{GUID}_10"
    assert rows[0]["DateCreated"] == "2021-12-01"
    assert rows[0]["DateUpdated"] == "2022-05-03"
    assert rows[0]["OriginalTags"] == "LDP;Planning"
    # Falls back to @id when dct:identifier is blank
    assert item_urls == [f"{GUID}_10"]
    assert rows[0]["License"] == "OGL3"


@pytest.mark.parametrize(
    "item_type,expected_rows",
    [("Image", 0), ("Hub Page", 0), ("Document Link", 2), ("Some New Type", 2), (None, 2)],
)
def test_non_data_items_are_skipped(harvest, item_type, expected_rows):
    rows, _ = harvest([make_dataset()], item_type=item_type)
    assert len(rows) == expected_rows


def test_portal_itself_is_skipped(harvest):
    rows, _ = harvest([make_dataset(**{"dct:identifier": f"{ITEM_PAGE}portal"})])
    assert rows == []


@pytest.mark.parametrize("url", [f"{ITEM_PAGE}{GUID}&sublayer=10", f"{GUID}_10"])
def test_get_item_finds_item_id(monkeypatch, url):
    requested = []

    def fake_get_json(url):
        requested.append(url)
        return {"licenseInfo": "Open Government Licence"}

    monkeypatch.setattr(dcat.processor, "get_json", fake_get_json)
    assert dcat.get_item(url) == {"licenseInfo": "Open Government Licence"}
    assert requested == [f"https://www.arcgis.com/sharing/rest/content/items/{GUID}?f=json"]


def test_get_item_unavailable(monkeypatch):
    monkeypatch.setattr(dcat.processor, "get_json", lambda url: "NULL")
    assert dcat.get_item("") == {}
    assert dcat.get_item(GUID) == {}


@pytest.mark.parametrize(
    "text,expected",
    [
        ("you agree to abide by the terms and conditions of the Open Government Licence 3.0.", "OGL3"),
        (
            "created by Moray Council for licence under an Open Government Licence "
            "(https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) for",
            "OGL3",
        ),
        ("This data is released under the terms of the Open Government Licence (OGL) (v3) - ", "OGL3"),
        (
            "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/2/",
            "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/2/",
        ),
        ("for licence under the INSPIRE Regulations 2009.", ""),
    ],
)
def test_parse_license(text, expected):
    assert dcat.parse_license(text) == expected
