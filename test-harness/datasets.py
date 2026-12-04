"""Registry of the CardDemo seed datasets (README "dataset" table)."""
import os

from copybook_parser import REPO_ROOT

ASCII_DIR = os.path.join(REPO_ROOT, "app", "data", "ASCII")
GOLDEN_DIR = os.path.join(REPO_ROOT, "golden-files")

# file -> copybook, record length (LRECL), primary key fields, mainframe dataset
DATASETS = {
    "acctdata.txt": {"copybook": "CVACT01Y", "lrecl": 300, "key": ["ACCT-ID"],
                     "dsn": "AWS.M2.CARDDEMO.ACCTDATA.PS"},
    "carddata.txt": {"copybook": "CVACT02Y", "lrecl": 150, "key": ["CARD-NUM"],
                     "dsn": "AWS.M2.CARDDEMO.CARDDATA.PS"},
    "custdata.txt": {"copybook": "CVCUS01Y", "lrecl": 500, "key": ["CUST-ID"],
                     "dsn": "AWS.M2.CARDDEMO.CUSTDATA.PS"},
    "cardxref.txt": {"copybook": "CVACT03Y", "lrecl": 50, "key": ["XREF-CARD-NUM"],
                     "dsn": "AWS.M2.CARDDEMO.CARDXREF.PS"},
    "dailytran.txt": {"copybook": "CVTRA06Y", "lrecl": 350, "key": ["DALYTRAN-ID"],
                      "dsn": "AWS.M2.CARDDEMO.DALYTRAN.PS"},
    "discgrp.txt": {"copybook": "CVTRA02Y", "lrecl": 50,
                    "key": ["DIS-ACCT-GROUP-ID", "DIS-TRAN-TYPE-CD", "DIS-TRAN-CAT-CD"],
                    "dsn": "AWS.M2.CARDDEMO.DISCGRP.PS"},
    "trancatg.txt": {"copybook": "CVTRA04Y", "lrecl": 60,
                     "key": ["TRAN-TYPE-CD", "TRAN-CAT-CD"],
                     "dsn": "AWS.M2.CARDDEMO.TRANCATG.PS"},
    "trantype.txt": {"copybook": "CVTRA03Y", "lrecl": 60, "key": ["TRAN-TYPE"],
                     "dsn": "AWS.M2.CARDDEMO.TRANTYPE.PS"},
    "tcatbal.txt": {"copybook": "CVTRA01Y", "lrecl": 50,
                    "key": ["TRANCAT-ACCT-ID", "TRANCAT-TYPE-CD", "TRANCAT-CD"],
                    "dsn": "AWS.M2.CARDDEMO.TCATBALF.PS"},
}


def lookup(filename: str) -> dict:
    return DATASETS[os.path.basename(filename)]
