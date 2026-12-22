import urllib.error
from urllib import request, parse
from urllib.error import HTTPError, URLError
import csv
import json
import os
import ssl
import time
from functools import wraps
from loguru import logger
import certifi

try:
    from run_report import report as run_report
except ImportError:
    from .run_report import report as run_report

# Seconds to wait for a response before giving up, so one slow source can't hang the run
REQUEST_TIMEOUT = 60

# Angus Council's server omits its intermediate certificate (#290), so we supply it.
# Remove this once their certificate chain is fixed.
_INTERMEDIATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs", "gsrsaovsslca2018.pem")
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
SSL_CONTEXT.load_verify_locations(cafile=_INTERMEDIATES)

class Processor:
    # Type should be one of the following: 'dcat', 'arcgis', 'usmart'
    def __init__(self, type):
        self.type = type
        self.header = [
            "Title",
            "Owner",
            "PageURL",
            "AssetURL",
            "FileName",
            "DateCreated",
            "DateUpdated",
            "FileSize",
            "FileSizeUnit",
            "FileType",
            "NumRecords",
            "OriginalTags",
            "ManualTags",
            "License",
            "Description",
        ]
        self.urls = {}

    def retry(ExceptionToCheck, tries=4, delay=3, backoff=2):
        """Retry calling the decorated function using an exponential backoff.

        http://www.saltycrane.com/blog/2009/11/trying-out-retry-decorator-python/
        original from: http://wiki.python.org/moin/PythonDecoratorLibrary#Retry

        :param ExceptionToCheck: the exception to check. may be a tuple of
            exceptions to check
        :type ExceptionToCheck: Exception or tuple
        :param tries: number of times to try (not retry) before giving up
        :type tries: int
        :param delay: initial delay between retries in seconds
        :type delay: int
        :param backoff: backoff multiplier e.g. value of 2 will double the delay
            each retry
        :type backoff: int
        """
        def deco_retry(f):

            @wraps(f)
            def f_retry(*args, **kwargs):
                mtries, mdelay = tries, delay
                while mtries > 1:
                    try:
                        return f(*args, **kwargs)
                    except ExceptionToCheck as e:
                        msg = "%s, Retrying in %d seconds..." % (str(e), mdelay)
                        logger.warning(msg)
                        time.sleep(mdelay)
                        mtries -= 1
                        mdelay *= backoff
                return f(*args, **kwargs)

            return f_retry  # true decorator

        return deco_retry

    @retry(HTTPError, tries=3, delay=60, backoff=2)
    def urlopen_with_retry(self, req):
        return request.urlopen(req, timeout=REQUEST_TIMEOUT, context=SSL_CONTEXT)

    def get_urls(self):
        with open("sources.csv", "r", encoding="utf-8") as file:
            csv_file = csv.DictReader(file)
            for row in csv_file:
                if row["Processor"] == self.type:
                    self.urls[row["Name"]] = row["Source URL"]

    def get_json(self, url):
        req = request.Request(url)
        try:
            resp = self.urlopen_with_retry(req)
            decoded_resp = resp.read().decode()

            return json.loads(decoded_resp)
        except HTTPError as err1:
            logger.exception("{} cannot be accessed. The URL returned: {} {}", url, err1.code, err1.reason)
            error_dict = {
                "url": url,
                "error_code": err1.code,
                "error_reason": err1.reason,
            }
        except URLError as err2:
            logger.exception("{} cannot be accessed. The URL returned: {}", url, err2.reason)
            error_dict = {
                "url": url,
                "error_code": "",
                "error_reason": str(err2.reason),
            }
        except OSError as err3:
            # Timeouts and connection resets while reading the response aren't wrapped in URLError
            logger.exception("{} cannot be accessed. The request failed: {}", url, err3)
            error_dict = {
                "url": url,
                "error_code": "",
                "error_reason": f"{type(err3).__name__}: {err3}",
            }
        run_report.record_http_error(**error_dict)
        with open("log.json", "a") as f:
            json.dump(error_dict, f)
        with open("log.md", "a") as file:
            file.write(
                f'| {error_dict["url"]} | {error_dict["error_code"]} | {error_dict["error_reason"]} | \n'
            )

        return "NULL" 

    def get_license(self, dataset):
        try:
            # Known Licenses info
            allLicenses = [
                "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
                "http://www.nationalarchives.gov.uk/doc/open-government-licence/version/2/",
                "http://opendatacommons.org/licenses/odbl/1-0/",
                "Open Data Commons Open Database License 1.0",
                "uk-ogl",
                "UK Open Government Licence (OGL)",
                "Open Government Licence 3.0 (United Kingdom)",
                "OGL3",
                "https://creativecommons.org/licenses/by/4.0/legalcode",
                "Creative Commons Attribution 4.0",
                "https://creativecommons.org/licenses/by-sa/3.0/",
            ]

            # Return License info, If License 'url' key available
            if "url" in dataset["attributes"]["structuredLicense"]:
                return dataset["attributes"]["structuredLicense"]["url"]
            # Check for License in 'text' key and return the license info, if license 'url' key not available
            elif "text" in dataset["attributes"]["structuredLicense"]:
                for license in allLicenses:
                    if license in dataset["attributes"]["structuredLicense"]["text"]:
                        return license
                return ""
            # Return '', if 'url' & 'text' key not available
            else:
                return ""
        except:
            return ""

    def write_csv(self, fname, prepped):
        with open(fname, "w", newline="", encoding="utf-8") as csvf:
            w = csv.writer(csvf, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
            w.writerow(self.header)
            for r in prepped:
                if r[-1]:
                    r[-1] = r[-1].replace("\n", " ")
                w.writerow(r)

    def write_json(self, fname, prepped):        
        with open(fname, "w", encoding="utf8") as json_file:
            json.dump(prepped, json_file, indent=4)

    def get_datasets(self, owner, url, fname):
        logger.warning("Override this method")

    def process(self, file_type = "csv"):
        self.get_urls()

        for name, url in self.urls.items():
            logger.info("{}", name)
            fname = os.path.join("data", self.type, f"{name}.{file_type}")
            # Isolate each source so one failure doesn't stop the others
            run_report.run_source(name, self.type, fname, self.get_datasets, name, url, fname)
