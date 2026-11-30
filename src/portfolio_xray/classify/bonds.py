"""Directly held bonds, CDs, money markets and private-markets funds, from description text."""

from __future__ import annotations

import re
from datetime import date

from ..models import UNKNOWN, AssetClass, Method, Position, SecurityType
from .common import Part

_DATE_FULL = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
_DATE_MONTH_YEAR = re.compile(
    r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\.?\s+(?:\d{1,2},?\s+)?(\d{4})\b",
    re.I,
)
_MONTHS = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
_YEAR_ONLY = re.compile(r"\b(?:DUE|DTD|MAT\w*)\s+(\d{4})\b|\b(20\d{2})\b\s*$", re.I)

_CD = re.compile(r"\bCERTIFICATE OF DEPOSIT\b|\bCD\b|\bBRKD CD\b|\bBROKERED CD\b", re.I)
_TREASURY = re.compile(
    r"\bU\.?S\.?\s*TREAS|\bUNITED STATES TREAS|\bT-?BILL\b|\bTREASURY (NOTE|BOND|BILL|STRIP)", re.I
)
_AGENCY = re.compile(
    r"\b(FNMA|FHLMC|FHLB|FFCB|FARMER MAC|GNMA|FEDERAL (HOME|NATIONAL|FARM))\b", re.I
)
_MBS = re.compile(r"\b(FNMA|FHLMC|GNMA|MORTGAGE|MTG|POOL|REMIC)\b", re.I)
_MUNI = re.compile(
    r"\b(MUNI|MUNICIPAL|REV(ENUE)? BD|GEN OBLIG|G\.?O\.? BD|SCH DIST|AUTH(ORITY)? REV)\b", re.I
)
_CORP = re.compile(
    r"\b(NOTE|NT|BOND|BD|DEBENTURE|SR|SENIOR)\b.*\b\d+(\.\d+)?%|"
    r"\b\d+(\.\d+)?%.*\b(NOTE|NT|BOND|BD)\b",
    re.I,
)
_MMF = re.compile(
    r"MONEY\s+M(AR)?K(E)?T|MONEY MKT|BANK DEPOSIT SWEEP|\bSWEEP\b|CASH RESERVES|"
    r"\bGOVT?\.? MM\b|\bTREASURY (CASH|MONEY)",
    re.I,
)
MMF_SYMBOLS = {"SPAXX", "FDRXX", "FZFXX", "FCASH", "FDIC", "QPTRQ", "WMPXX", "VMFXX", "SWVXX",
               "SPRXX", "FZDXX", "VMMXX", "SNVXX"}  # fmt: skip
_PRIVATE = re.compile(r"PRIVATE (MARKETS?|EQUITY|CREDIT|CAPITAL)", re.I)


def parse_maturity(description: str) -> date | None:
    m = _DATE_FULL.search(description)
    if m:
        mo, d, y = int(m[1]), int(m[2]), int(m[3])
        y += 2000 if y < 100 else 0
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    m = _DATE_MONTH_YEAR.search(description)
    if m:
        return date(int(m[2]), _MONTHS[m[1][:3].upper()], 1)
    m = _YEAR_ONLY.search(description)
    if m:
        return date(int(m[1] or m[2]), 12, 31)
    return None


def maturity_bucket(maturity: date | None, as_of: date) -> str:
    """short < 3y, intermediate 3-10y, long > 10y; Unknown without a date."""
    if maturity is None:
        return UNKNOWN
    years = (maturity - as_of).days / 365.25
    if years < 3:
        return "Short"
    if years <= 10:
        return "Intermediate"
    return "Long"


def bond_type_from_text(description: str) -> str | None:
    if _CD.search(description):
        return "CD"
    if _TREASURY.search(description):
        return "Treasury"
    if _AGENCY.search(description):
        return "Agency MBS" if _MBS.search(description) else "Agency"
    if _MUNI.search(description):
        return "Muni"
    if _CORP.search(description):
        return "Corporate"
    return None


def is_money_market(p: Position) -> bool:
    if p.security_type in (SecurityType.MMF, SecurityType.CASH):
        return True
    if p.symbol and p.symbol.upper().rstrip("*") in MMF_SYMBOLS:
        return True
    return bool(_MMF.search(p.description))


def is_private_markets(p: Position) -> bool:
    return p.security_type is SecurityType.PRIVATE_EQUITY or bool(_PRIVATE.search(p.description))


def cash_part(p: Position, why: str) -> Part:
    return Part(1.0, AssetClass.CASH.value, Method.HEURISTIC, p.description, note=why)


def private_part(p: Position) -> Part:
    return Part(
        1.0, AssetClass.PRIVATE_EQUITY.value, Method.HEURISTIC, p.description,
        note="private-markets fund matched by name",
    )  # fmt: skip


def direct_bond_part(p: Position, as_of: date, cd_short_as_cash: bool) -> Part | None:
    """A bond or CD identified by its type or its description. None when it is neither."""
    btype = bond_type_from_text(p.description)
    if btype is None and p.security_type is SecurityType.CD:
        btype = "CD"
    if btype is None and p.security_type is not SecurityType.BOND:
        return None
    maturity = parse_maturity(p.description)
    bucket = maturity_bucket(maturity, as_of)
    if btype == "CD" and cd_short_as_cash and maturity and (maturity - as_of).days <= 365:
        return cash_part(p, "CD maturing within a year, counted as Cash (setting)")
    return Part(
        1.0, AssetClass.US_BONDS.value, Method.HEURISTIC, p.description, region="US",
        bond_type=btype or UNKNOWN, maturity_bucket=bucket,
        note="bond identified from its description",
    )  # fmt: skip


# --- bonds held inside funds (N-PORT) -----------------------------------------------------
DEBT_CATEGORIES = {"DBT", "ABS-MBS", "ABS-CBDO", "ABS-O", "ABS-APCP", "LON", "SN"}
_AGENCY_ISSUERS = {"USGSE", "USGA"}


def nport_bond_type(issuer_category: str | None, asset_category: str | None) -> str:
    """Design table: issuer category and asset category -> bond type."""
    issuer, asset = (issuer_category or "").upper(), (asset_category or "").upper()
    if issuer == "UST":
        return "Treasury"
    if issuer in _AGENCY_ISSUERS:
        return "Agency MBS" if asset.startswith("ABS-MBS") else "Agency"
    if issuer == "MUN":
        return "Muni"
    if issuer == "NUSS":
        return "Foreign Government"
    if issuer == "CORP":
        return "Securitized" if asset.startswith("ABS") else "Corporate"
    return UNKNOWN


def nport_maturity_bucket(asset_category: str | None, maturity: str | None, as_of: date) -> str:
    """Mortgage pools are labelled Mortgage: their 30-year contractual maturity overstates Long."""
    if (asset_category or "").upper().startswith("ABS-MBS"):
        return "Mortgage"
    if not maturity:
        return UNKNOWN
    try:
        return maturity_bucket(date.fromisoformat(maturity[:10]), as_of)
    except ValueError:
        return UNKNOWN


def nport_bond_region(country: str | None) -> str:
    if not country:
        return UNKNOWN
    return "US" if country.upper() == "US" else "International"


# --- directly held bonds identified through OpenFIGI --------------------------------------
_UST_NAME = re.compile(r"\bUS TREAS|\bU\.?S\.? TREAS|\bUNITED STATES TREAS|^T \d|^UST\b", re.I)
_AGENCY_NAME = re.compile(
    r"\bFHLB|\bFNMA|\bFHLMC|\bFFCB|\bFARMER|\bFEDERAL (HOME|NATIONAL|FARM)|\bTENNESSEE VALLEY|"
    r"\bGNMA|\bFREDDIE|\bFANNIE",
    re.I,
)
_AGENCY_MBS_NAME = re.compile(
    r"^(FNCL|FNCI|FGLMC|G2SF|GNSF|FN|FH|G2)\b|\bFNMA|\bFHLMC|\bGNMA", re.I
)


def bond_type_from_figi(market_sector: str | None, name: str | None) -> str:
    """Bond type from OpenFIGI's market sector and the security name. Unknown when unsure."""
    sector, n = (market_sector or "").strip().lower(), (name or "").strip()
    if sector == "muni":
        return "Muni"
    if sector == "corp":
        return "Corporate"
    if sector == "mtge":
        return "Agency MBS" if _AGENCY_MBS_NAME.search(n) else "Securitized"
    if sector == "govt":
        if _UST_NAME.search(n):
            return "Treasury"
        if _AGENCY_NAME.search(n):
            return "Agency"
        return "Foreign Government"
    return UNKNOWN


def direct_bond_from_figi(
    p: Position, market_sector: str | None, figi_name: str | None, as_of: date
) -> Part | None:
    """A directly held bond whose CUSIP OpenFIGI identified. None when the sector says it is
    not a bond."""
    btype = bond_type_from_figi(market_sector, figi_name)
    if btype == UNKNOWN:
        return None
    maturity = parse_maturity(p.description) or parse_maturity(figi_name or "")
    bucket = "Mortgage" if btype == "Agency MBS" else maturity_bucket(maturity, as_of)
    intl = btype == "Foreign Government"
    return Part(
        1.0,
        AssetClass.INTL_BONDS.value if intl else AssetClass.US_BONDS.value,
        Method.LOOKTHROUGH,
        figi_name or p.description,
        region="International" if intl else "US",
        bond_type=btype,
        maturity_bucket=bucket,
        note=f"bond identified by OpenFIGI ({market_sector})",
    )
