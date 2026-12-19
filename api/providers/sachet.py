"""NDMA SACHET CAP 1.2 / RSS feed adapter for Maharashtra.

Preserves original issuer, identifier, issue time, valid area, expiry,
instructions, status, msg_type (Alert/Update/Cancel), and references.
Deduplicates repeated deliveries by (identifier, payload_hash).
Never fabricates alerts or claims live status without a valid parsed response.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from .. import store

SACHET_CAP_FEED_URL = "https://sachet.ndma.gov.in/CapFeed"
CAP_NS = {"cap": "urn:oasis:names:tc:emergency:cap:1.2"}
MAHARASHTRA_BOUNDS = (72.6, 15.6, 80.9, 22.1)  # min_lon, min_lat, max_lon, max_lat


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_text(elem: ET.Element, name: str) -> str | None:
    for child in elem:
        if _local(child.tag) == name and child.text:
            return child.text.strip()
    return None


def _parse_iso(val: str | None) -> str | None:
    if not val:
        return None
    s = val.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return None


def _parse_cap_polygon(poly_text: str | None) -> dict[str, Any] | None:
    """Parse CAP space-separated 'lat,lon lat,lon ...' polygon string into GeoJSON Polygon."""
    if not poly_text:
        return None
    ring: list[list[float]] = []
    for pair in poly_text.strip().split():
        parts = pair.split(",")
        if len(parts) != 2:
            continue
        try:
            lat = float(parts[0])
            lon = float(parts[1])
        except ValueError:
            continue
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            ring.append([lon, lat])
    if len(ring) < 3:
        return None
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def parse_cap_alert_xml(xml_text: str, *, source_url: str | None = None, is_exercise: bool = False) -> dict[str, Any]:
    """Parse a single CAP 1.2 <alert> XML document preserving all original metadata."""
    root = ET.fromstring(xml_text)
    if _local(root.tag) != "alert":
        raise ValueError(f"Expected CAP <alert> root element, got <{_local(root.tag)}>.")
    identifier = _find_text(root, "identifier")
    if not identifier:
        raise ValueError("CAP alert missing required <identifier>.")
    sender = _find_text(root, "sender")
    sent_at = _parse_iso(_find_text(root, "sent"))
    status = _find_text(root, "status") or "Actual"
    msg_type = _find_text(root, "msgType") or "Alert"
    scope = _find_text(root, "scope")
    references_text = _find_text(root, "references")

    info = next((c for c in root if _local(c.tag) == "info"), None)
    language = None
    headline = None
    description = None
    instruction = None
    severity = None
    certainty = None
    urgency = None
    effective_at = sent_at
    expires_at = None
    area_desc = None
    geom_obj = None

    if info is not None:
        language = _find_text(info, "language")
        headline = _find_text(info, "headline")
        description = _find_text(info, "description")
        instruction = _find_text(info, "instruction")
        severity = _find_text(info, "severity")
        certainty = _find_text(info, "certainty")
        urgency = _find_text(info, "urgency")
        effective_at = _parse_iso(_find_text(info, "effective")) or sent_at
        expires_at = _parse_iso(_find_text(info, "expires"))
        area = next((c for c in info if _local(c.tag) == "area"), None)
        if area is not None:
            area_desc = _find_text(area, "areaDesc")
            poly_text = _find_text(area, "polygon")
            geom_obj = _parse_cap_polygon(poly_text)

    canonical = json.dumps(
        {
            "identifier": identifier,
            "sender": sender,
            "msg_type": msg_type,
            "status": status,
            "sent_at": sent_at,
            "expires_at": expires_at,
            "references_text": references_text,
            "area_desc": area_desc,
            "headline": headline,
            "description": description,
            "instruction": instruction,
        },
        sort_keys=True,
    )
    payload_hash = hashlib.sha256(canonical.encode("utf8")).hexdigest()

    return {
        "identifier": identifier,
        "sender": sender,
        "msg_type": msg_type,
        "status": status,
        "scope": scope,
        "sent_at": sent_at,
        "effective_at": effective_at,
        "expires_at": expires_at,
        "references_text": references_text,
        "area_desc": area_desc,
        "geometry_geojson": json.dumps(geom_obj) if geom_obj else None,
        "original_headline": headline,
        "original_description": description,
        "instruction": instruction,
        "language": language,
        "severity": severity,
        "certainty": certainty,
        "urgency": urgency,
        "payload_hash": payload_hash,
        "source_url": source_url,
        "is_exercise": bool(is_exercise),
    }


def parse_rss_or_cap_feed(xml_text: str, *, source_url: str | None = None, is_exercise: bool = False) -> list[dict[str, Any]]:
    """Parse either a standalone CAP <alert> or an RSS/Atom wrapper containing CAP alerts or alert items."""
    stripped = (xml_text or "").lstrip()
    if stripped.lower().startswith("<!doctype html") or stripped.lower().startswith("<html"):
        raise ValueError("Feed returned HTML web page instead of XML CAP/RSS payload.")
    root = ET.fromstring(xml_text)
    tag = _local(root.tag)
    if tag == "alert":
        return [parse_cap_alert_xml(xml_text, source_url=source_url, is_exercise=is_exercise)]

    alerts: list[dict[str, Any]] = []
    for elem in root.iter():
        if _local(elem.tag) == "alert":
            alerts.append(parse_cap_alert_xml(ET.tostring(elem, encoding="unicode"), source_url=source_url, is_exercise=is_exercise))
        elif _local(elem.tag) == "item":
            guid = _find_text(elem, "guid") or _find_text(elem, "link") or _find_text(elem, "title")
            if not guid:
                continue
            title = _find_text(elem, "title")
            desc = _find_text(elem, "description")
            pub = _parse_iso(_find_text(elem, "pubDate"))
            author = _find_text(elem, "author") or "NDMA SACHET RSS"
            canonical = json.dumps({"identifier": guid, "title": title, "desc": desc, "pub": pub}, sort_keys=True)
            alerts.append(
                {
                    "identifier": guid,
                    "sender": author,
                    "msg_type": "Alert",
                    "status": "Actual",
                    "scope": "Public",
                    "sent_at": pub,
                    "effective_at": pub,
                    "expires_at": None,
                    "references_text": None,
                    "area_desc": _find_text(elem, "category"),
                    "geometry_geojson": None,
                    "original_headline": title,
                    "original_description": desc,
                    "instruction": None,
                    "language": None,
                    "severity": None,
                    "certainty": None,
                    "urgency": None,
                    "payload_hash": hashlib.sha256(canonical.encode("utf8")).hexdigest(),
                    "source_url": source_url,
                    "is_exercise": bool(is_exercise),
                }
            )
    return alerts


def persist_sachet_alerts(q, alerts: list[dict[str, Any]], *, received_at: str | None = None) -> dict[str, int]:
    """Deduplicate and store SACHET alerts without overwriting original history."""
    now_iso = received_at or store.utcnow_iso()
    inserted = 0
    deduplicated = 0
    cancelled = 0
    updated = 0
    for a in alerts:
        dup = q(
            "SELECT id FROM sachet_alerts WHERE identifier=%s AND payload_hash=%s",
            (a["identifier"], a["payload_hash"]),
        ).fetchone()
        if dup:
            deduplicated += 1
            continue
        q(
            """INSERT INTO sachet_alerts
               (id, identifier, sender, msg_type, status, scope, sent_at, effective_at, expires_at,
                references_text, area_desc, geometry_geojson, original_headline, original_description,
                instruction, language, severity, certainty, urgency, payload_hash, source_url, is_exercise, received_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                store.new_id("sac"),
                a["identifier"],
                a.get("sender"),
                a.get("msg_type") or "Alert",
                a.get("status") or "Actual",
                a.get("scope"),
                a.get("sent_at"),
                a.get("effective_at"),
                a.get("expires_at"),
                a.get("references_text"),
                a.get("area_desc"),
                a.get("geometry_geojson"),
                a.get("original_headline"),
                a.get("original_description"),
                a.get("instruction"),
                a.get("language"),
                a.get("severity"),
                a.get("certainty"),
                a.get("urgency"),
                a["payload_hash"],
                a.get("source_url"),
                bool(a.get("is_exercise", False)),
                now_iso,
            ),
        )
        inserted += 1
        if str(a.get("msg_type") or "").lower() == "cancel":
            cancelled += 1
        elif str(a.get("msg_type") or "").lower() == "update":
            updated += 1
    return {"inserted": inserted, "deduplicated": deduplicated, "updated": updated, "cancelled": cancelled}


def reconcile_active_alerts(alerts: list[dict[str, Any]], *, now_iso: str | None = None, area_filter: str | None = None) -> dict[str, Any]:
    """Resolve current active, updated, cancelled, expired, and outside-coverage alert lists."""
    now_dt = datetime.fromisoformat((now_iso or store.utcnow_iso()).replace("Z", "+00:00"))
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)

    cancelled_refs: set[str] = set()
    superseded_ids: set[str] = set()
    for a in alerts:
        refs = (a.get("references_text") or "").strip()
        ref_ids = [chunk.split(",")[1].strip() for chunk in refs.split() if len(chunk.split(",")) >= 2]
        if str(a.get("msg_type") or "").lower() == "cancel":
            cancelled_refs.update(ref_ids)
            cancelled_refs.add(a["identifier"])
        elif str(a.get("msg_type") or "").lower() == "update":
            superseded_ids.update(ref_ids)

    active: list[dict[str, Any]] = []
    cancelled: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []
    outside_coverage: list[dict[str, Any]] = []

    area_kw = (area_filter or "").strip().lower()
    for a in alerts:
        ident = a["identifier"]
        if ident in superseded_ids:
            continue
        if ident in cancelled_refs or str(a.get("msg_type") or "").lower() == "cancel":
            cancelled.append(a)
            continue
        exp = _parse_iso(a.get("expires_at"))
        if exp and datetime.fromisoformat(exp.replace("Z", "+00:00")) <= now_dt:
            expired.append(a)
            continue
        if area_kw:
            desc = (a.get("area_desc") or "").lower()
            head = (a.get("original_headline") or "").lower()
            if desc and area_kw not in desc and area_kw not in head and "maharashtra" not in desc and "thane" not in desc:
                outside_coverage.append(a)
                continue
        active.append(a)

    return {
        "active": active,
        "cancelled": cancelled,
        "expired": expired,
        "outside_coverage": outside_coverage,
    }


def fetch_live_sachet_feed(feed_url: str | None = None, timeout: float = 10.0) -> dict[str, Any]:
    """Attempt read-only HTTP fetch of NDMA SACHET CAP/RSS endpoint. Fails honestly when HTML or offline."""
    url = (feed_url or SACHET_CAP_FEED_URL).strip()
    fetched_at = store.utcnow_iso()
    try:
        resp = httpx.get(url, timeout=timeout, follow_redirects=True)
        if resp.status_code != 200:
            return {
                "state": "source_unavailable",
                "fetched_at": fetched_at,
                "source_url": url,
                "reason": f"HTTP {resp.status_code} from SACHET feed endpoint.",
                "alerts": [],
            }
        ctype = resp.headers.get("content-type", "")
        if "html" in ctype.lower() and "xml" not in ctype.lower():
            return {
                "state": "source_unavailable",
                "fetched_at": fetched_at,
                "source_url": url,
                "reason": "Configured SACHET URL returned an HTML portal page rather than an XML RSS/CAP feed; set SACHET_FEED_URL to the Maharashtra RSS/XML URL.",
                "alerts": [],
            }
        alerts = parse_rss_or_cap_feed(resp.text, source_url=url, is_exercise=False)
        return {
            "state": "ok" if alerts else "no_active_alert",
            "fetched_at": fetched_at,
            "source_url": url,
            "reason": "" if alerts else "Valid feed received with zero active alerts.",
            "alerts": alerts,
        }
    except Exception as exc:
        return {
            "state": "source_unavailable",
            "fetched_at": fetched_at,
            "source_url": url,
            "reason": f"SACHET feed unreachable ({type(exc).__name__}).",
            "alerts": [],
        }
