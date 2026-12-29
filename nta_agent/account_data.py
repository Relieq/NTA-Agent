"""What an account's player chose and its agent learned, as one zip: move it to another PC, or
start a new account from the choices of the first. Never holds a token, a key or a message."""
from __future__ import annotations

import copy
import io
import json
import time
import zipfile
from pathlib import Path

from nta_agent.fileswap import swap_in

MAX_BYTES = 2_000_000
FILES = {"profile.json": dict, "forge_targets.json": dict, "held_builds.json": list,
         "talk_settings.json": dict, "lessons.json": list, "injury_origins.json": dict}


class BadBundle(ValueError):
    """The file cannot be used; the message is for the player."""


class OtherCity(BadBundle):
    """It looks like the data of another account: ask before going on."""


def export(cfg) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, kind in FILES.items():
            try:
                data = json.loads((Path(cfg.log_dir) / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, kind):
                z.writestr(name, json.dumps(data, ensure_ascii=False, indent=1))
    return out.getvalue()


def read_bundle(raw: bytes) -> dict:
    """``{file name: content}``. Every entry has to be one we know, or nothing is accepted."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError) as e:
        raise BadBundle("đây không phải file zip dữ liệu") from e
    if len({i.filename for i in infos}) != len(infos) or any(i.filename not in FILES for i in infos):
        raise BadBundle("file zip có thứ lạ bên trong, không nhập")
    if not infos:
        raise BadBundle("file zip không có dữ liệu nào")
    out, left = {}, MAX_BYTES
    for i in infos:
        try:
            with z.open(i) as f:
                data = f.read(left + 1)     # the size in the header may lie
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
            raise BadBundle(f"không đọc được {i.filename}") from e
        left -= len(data)
        if left < 0:
            raise BadBundle("dữ liệu quá lớn, không nhập")
        try:
            value = json.loads(data.decode("utf-8-sig"))
        except ValueError as e:
            raise BadBundle(f"{i.filename} bị hỏng") from e
        if not isinstance(value, FILES[i.filename]):
            raise BadBundle(f"{i.filename} sai định dạng")
        out[i.filename] = value
    profile = out.get("profile.json") or {}
    if any(k in profile and not isinstance(profile[k], dict)
           for k in ("army", "occupy", "build", "revive", "leveling", "logistics", "forge")):
        raise BadBundle("profile.json sai định dạng")
    return out


def _city(profile) -> int:
    try:
        return int(((profile or {}).get("army") or {}).get("home_city") or 0)
    except (TypeError, ValueError, AttributeError):
        return 0


def _city_of(cfg) -> int:
    for path, pick in ((cfg.snapshot_path, lambda d: int(d.get("main_city_index") or 0)),
                       (cfg.profile_path, _city)):
        try:
            city = pick(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if city:
            return city
    return 0


def import_(cfg, raw: bytes, *, others=(), force: bool = False) -> list[str]:
    """Replace this account's choices by the bundle's (the old ones are kept as a zip in
    ``<run>/import_backup``). ``others``: the cfgs of the other accounts. Returns the files."""
    files = read_bundle(raw)
    city = _city(files.get("profile.json"))
    if city and not force:
        mine = _city_of(cfg)
        if (mine and mine != city) or any(_city_of(o) == city for o in others):
            raise OtherCity("có vẻ đây là dữ liệu của tài khoản khác (thành chính không khớp)")
    run = Path(cfg.log_dir)
    run.mkdir(parents=True, exist_ok=True)
    old = export(cfg)
    with zipfile.ZipFile(io.BytesIO(old)) as z:
        if z.namelist():
            keep = run / "import_backup"
            keep.mkdir(exist_ok=True)
            (keep / time.strftime("%Y%m%d-%H%M%S.zip")).write_bytes(old)
    staged = []
    for name, value in files.items():
        tmp = run / (name + ".import")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
        staged.append((tmp, run / name))
    for tmp, dst in staged:
        swap_in(tmp, dst)
    (run / "brain_retired").unlink(missing_ok=True)    # the bundle may carry its settings back
    return [dst.name for _, dst in staged]


def seed(cfg, main_cfg) -> bool:
    """A new account without data starts from the first one's choices, minus everything that
    names an army, an equip or a cell. False when it already has its own."""
    from nta_agent.execution.profile import DEFAULT_PROFILE, load_profile, save_profile
    if Path(cfg.profile_path).exists():
        return False
    new, src = load_profile(cfg.profile_path), load_profile(main_cfg.profile_path)
    for field in ("occupy", "build", "revive", "forge"):
        setattr(new, field, copy.deepcopy(getattr(src, field)))
    new.leveling = {**copy.deepcopy(src.leveling), "groups": []}
    new.army = {**copy.deepcopy(DEFAULT_PROFILE["army"]), "onetile": bool(src.army.get("onetile"))}
    save_profile(new, cfg.profile_path)
    try:
        talk = Path(main_cfg.log_dir) / "talk_settings.json"
        (Path(cfg.log_dir) / "talk_settings.json").write_bytes(talk.read_bytes())
    except OSError:
        pass
    return True
