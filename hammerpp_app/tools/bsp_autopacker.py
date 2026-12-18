"""Built-in Source Engine BSP Auto-Packer (LUMP_PAKFILE, lump 40).

Scans a compiled .vmf for all referenced custom materials (.vmt/.vtf) and models (.mdl/.vvd/.dx90.vtx/.phy),
packs them into a Source-compatible uncompressed ZIP (ZIP_STORED), and injects it directly into
LUMP_PAKFILE (lump 40) of the compiled .bsp — just like CompilePal / VIDE, built right into F9!
"""

import io
import os
import re
import struct
import zipfile


def _collect_vmf_asset_refs(vmf_path: str):
    """Return (materials_set, models_set) referenced in the .vmf."""
    mats = set()
    mdls = set()
    with open(vmf_path, "r", encoding="utf-8", errors="ignore") as f:
        txt = f.read()
    for m in re.findall(r'"material"\s+"([^"]+)"', txt, re.I):
        mu = m.replace("\\", "/").strip()
        if mu and mu != "0" and not mu.upper().startswith("TOOLS/"):
            mats.add(mu.lower())
    for mp in re.findall(r'"model"\s+"([^"]+\.mdl)"', txt, re.I):
        mdls.add(mp.replace("\\", "/").strip().lower())
    return mats, mdls


def _build_search_roots(vmf_path: str):
    roots = []
    map_dir = os.path.dirname(os.path.abspath(vmf_path))
    roots.append(map_dir)
    roots.append(os.path.dirname(map_dir))
    # Also include extracted BSP pak cache & GMod loose addons
    pak_cache = os.path.expanduser("~/.cache/blendersmashing/bsp_pak")
    if os.path.isdir(pak_cache):
        for sub in sorted(os.listdir(pak_cache)):
            p = os.path.join(pak_cache, sub)
            if os.path.isdir(p):
                roots.append(p)
    gmod_addons = os.path.expanduser("~/.local/share/Steam/steamapps/common/GarrysMod/garrysmod/addons")
    if os.path.isdir(gmod_addons):
        for sub in sorted(os.listdir(gmod_addons)):
            p = os.path.join(gmod_addons, sub)
            if os.path.isdir(p):
                roots.append(p)
    return [r for r in roots if os.path.isdir(r)]


def _find_loose_file(roots, rel_path: str):
    rel_l = rel_path.replace("\\", "/").lstrip("/")
    for r in roots:
        cand = os.path.join(r, rel_l)
        if os.path.isfile(cand):
            return cand
    return None


def auto_pack_bsp(vmf_path: str, bsp_path: str) -> str:
    """Pack loose custom materials & models referenced by vmf_path into bsp_path's LUMP_PAKFILE (lump 40)."""
    if not os.path.isfile(vmf_path) or not os.path.isfile(bsp_path):
        return "Auto-Pack skipped: VMF or BSP not found."

    mats, mdls = _collect_vmf_asset_refs(vmf_path)
    roots = _build_search_roots(vmf_path)

    files_to_pack = {}  # archive_rel_path -> disk_path

    def _add_if_found(rel_path: str):
        norm = rel_path.replace("\\", "/").lstrip("/").lower()
        if norm in files_to_pack:
            return
        disk = _find_loose_file(roots, norm)
        if disk:
            files_to_pack[norm] = disk

    # 1. Materials (.vmt + referenced $basetexture / $bumpmap .vtf)
    for m in mats:
        vmt_rel = f"materials/{m}.vmt" if not m.startswith("materials/") else (m if m.endswith(".vmt") else f"{m}.vmt")
        disk_vmt = _find_loose_file(roots, vmt_rel)
        if disk_vmt:
            files_to_pack[vmt_rel] = disk_vmt
            try:
                vtxt = open(disk_vmt, "r", encoding="utf-8", errors="ignore").read()
                for key in ("basetexture", "basetexture2", "bumpmap", "envmapmask"):
                    for ref in re.findall(rf'"?\${key}"?\s+"?([^"\s\r\n]+)"?', vtxt, re.I):
                        ref_n = ref.replace("\\", "/").lstrip("/").lower()
                        if not ref_n.endswith(".vtf"):
                            ref_n += ".vtf"
                        if not ref_n.startswith("materials/"):
                            ref_n = "materials/" + ref_n
                        _add_if_found(ref_n)
            except Exception:
                pass

    # 2. Models (.mdl, .vvd, .dx90.vtx, .dx80.vtx, .sw.vtx, .phy)
    for mp in mdls:
        base = mp[:-4] if mp.endswith(".mdl") else mp
        for ext in (".mdl", ".vvd", ".dx90.vtx", ".dx80.vtx", ".sw.vtx", ".phy"):
            _add_if_found(base + ext)

    if not files_to_pack:
        return "Auto-Pack: 0 custom loose assets to pack (all stock VPK)."

    # Build Source-compatible uncompressed ZIP (ZIP_STORED)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for rel, disk in sorted(files_to_pack.items()):
            zf.write(disk, arcname=rel)
    pak_bytes = buf.getvalue()

    # Inject pak_bytes into BSP LUMP_PAKFILE (lump 40, header offset 8 + 40*16 = 648)
    with open(bsp_path, "rb") as f:
        bsp_data = bytearray(f.read())
    if len(bsp_data) < 1036 or bsp_data[:4] != b"VBSP":
        return "Auto-Pack skipped: invalid VBSP header."

    # Pad to 4-byte boundary and append pakfile at end of BSP
    while len(bsp_data) % 4 != 0:
        bsp_data.append(0)
    pak_offset = len(bsp_data)
    bsp_data.extend(pak_bytes)

    # Update lump 40 directory entry: (fileofs, filelen, version, fourCC)
    lump40_pos = 8 + 40 * 16
    struct.pack_into("<iiii", bsp_data, lump40_pos, pak_offset, len(pak_bytes), 0, 0)

    with open(bsp_path, "wb") as f:
        f.write(bsp_data)

    return f"Auto-Pack OK: packed {len(files_to_pack)} custom asset(s) ({len(pak_bytes) / 1024:.1f} KB) into LUMP_PAKFILE."
