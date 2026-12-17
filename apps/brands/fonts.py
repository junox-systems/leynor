"""Minimal font metadata inference (SFNT TTF/OTF name table + filename fallback)."""

from __future__ import annotations

from pathlib import Path
import re
import struct


def _clean_stem(filename: str) -> str:
    stem = Path(filename).stem
    # Drop common variable/weight suffixes like -VariableFont_wght, -Regular, _wght
    stem = re.sub(r"[-_](VariableFont|VF|Regular|Bold|Italic|Medium|SemiBold|Light).*$", "", stem, flags=re.I)
    # Split CamelCase: SchibstedGrotesk -> Schibsted Grotesk
    stem = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    stem = re.sub(r"[-_]+", " ", stem).strip()
    return stem or "Custom Font"


def _parse_sfnt_names(data: bytes) -> dict[int, str]:
    if len(data) < 12:
        return {}
    sfnt_version, num_tables = struct.unpack(">4sH", data[:6])
    if sfnt_version not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        return {}
    name_offset = name_length = 0
    for i in range(min(num_tables, 64)):
        rec_off = 12 + i * 16
        if rec_off + 16 > len(data):
            break
        tag, _csum, off, length = struct.unpack(">4s3I", data[rec_off : rec_off + 16])
        if tag == b"name":
            name_offset, name_length = off, length
            break
    if not name_offset or name_offset + 6 > len(data):
        return {}
    _fmt, count, string_offset = struct.unpack(">3H", data[name_offset : name_offset + 6])
    storage_start = name_offset + string_offset
    found: dict[int, str] = {}
    for i in range(min(count, 256)):
        rec_off = name_offset + 6 + i * 12
        if rec_off + 12 > len(data):
            break
        plat_id, _enc_id, _lang_id, name_id, length, str_off = struct.unpack(
            ">6H", data[rec_off : rec_off + 12]
        )
        if name_id not in (1, 2, 16) or length == 0:
            continue
        start = storage_start + str_off
        end = start + length
        if end > len(data) or end > name_offset + name_length:
            continue
        raw = data[start:end]
        if plat_id in (0, 3):
            decoded = raw.decode("utf-16-be", errors="ignore").strip()
        elif plat_id == 1:
            decoded = raw.decode("latin-1", errors="ignore").strip()
        else:
            continue
        if decoded and (name_id not in found or plat_id == 3):
            found[name_id] = decoded
    return found


def infer_font_metadata(file_obj) -> tuple[str, str]:
    """Return (family, style) inferred from font bytes or filename."""
    pos = file_obj.tell() if hasattr(file_obj, "tell") else None
    try:
        if hasattr(file_obj, "seek"):
            file_obj.seek(0)
        data = file_obj.read(262_144) if hasattr(file_obj, "read") else b""
    finally:
        if pos is not None and hasattr(file_obj, "seek"):
            file_obj.seek(pos)

    names = _parse_sfnt_names(data)
    filename = getattr(file_obj, "name", "") or ""
    family = (names.get(16) or names.get(1) or _clean_stem(filename))[:80]
    subfamily = (names.get(2) or filename).lower()
    style = "italic" if "italic" in subfamily else "normal"
    return family, style
