# -*- coding: utf-8 -*-
"""鱼种表与档位判定（对应原版 fish_species + fish_grade，去掉云端同步）。

两层表：
    内置 = data/fish_weights.json（252 条官方口径）
    用户 = data/species_user.json（本机手工新增/修改，随便加，不限来源）
用户表同名/同 key 覆盖内置；没填的阈值（null）视为未知，不参与判档。
"""
from __future__ import annotations

import json
import os
import threading
import time

from . import paths

DATA = paths.RF_DATA
BUILTIN_PATH = os.path.join(DATA, "fish_weights.json")
PROJECT_DATA = paths.USER_TOP_DATA
USER_PATH = os.path.join(PROJECT_DATA, "species_user.json")
UNKNOWN_PATH = os.path.join(PROJECT_DATA, "species_unknown.json")
paths.seed_user_file(os.path.join(paths.BUNDLE_TOP_DATA, "species_user.json"), USER_PATH)

GRADE_LABELS = {0: "未知", 1: "不达标", 2: "达标", 3: "稀有★", 4: "超级稀有◆"}
RARITY_CHOICES = ("", "常见", "罕见", "稀有", "超级罕见")
_EPIC_WORDS = ("редчайш", "very rare", "极其罕见", "超级罕见")
_RARE_WORDS = ("редк", "rare", "罕见", "稀有")

_lock = threading.RLock()
_cache: dict = {}


def _norm(k: str | None) -> str:
    return (k or "").strip().lower().replace(".", "_")


def _load_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path: str, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _int_or_none(v):
    if v is None or v == "":
        return None
    try:
        n = int(round(float(v)))
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def builtin() -> dict[str, dict]:
    if "builtin" not in _cache:
        raw = (_load_json(BUILTIN_PATH, {}) or {}).get("fish") or {}
        out = {}
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            out[_norm(k)] = {
                "key": k, "name": v.get("name_zh") or k,
                "zachet_g": _int_or_none(v.get("zachet_g")),
                "trophy_g": _int_or_none(v.get("trophy_g")),
                "rare_trophy_g": _int_or_none(v.get("rare_trophy_g")),
                "rarity_ru": v.get("rarity_ru") or "",
                "source": "builtin",
            }
        _cache["builtin"] = out
    return _cache["builtin"]


def user() -> dict[str, dict]:
    raw = _load_json(USER_PATH, None)
    if not isinstance(raw, dict):
        # 外置种子不存在/损坏时，回退用打包内置的用户鱼种表（源码模式同路径无副作用）
        raw = _load_json(os.path.join(paths.BUNDLE_TOP_DATA, "species_user.json"), {}) or {}
    fish = raw.get("fish") if isinstance(raw, dict) else {}
    out = {}
    if isinstance(fish, dict):
        for k, v in fish.items():
            if isinstance(v, dict):
                e = dict(v)
                e.setdefault("name", k)
                e["source"] = "user"
                out[e.get("name") or k] = e
    return out


def save_user(fish: dict):
    _save_json(USER_PATH, {"schema_version": 1, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "fish": fish})


def merged() -> dict[str, dict]:
    """name → entry。用户表覆盖内置同名条目。"""
    out = {}
    for e in builtin().values():
        out[e["name"]] = dict(e)
    for n, e in user().items():
        out[n] = dict(e)
    return out


def by_key(key: str | None) -> dict | None:
    k = _norm(key)
    if not k:
        return None
    for e in merged().values():
        if _norm(e.get("key")) == k:
            return e
    # 兜底：用户同名条目 key 填错覆盖了内置条目时，不允许把游戏真实存在的内置鱼判成「未收录」。
    # 保留游戏真实内置 key 可命中，同时合并用户自定义的非空重量阈值/品级设置。
    for be in builtin().values():
        if _norm(be.get("key")) == k:
            ue = user().get(be["name"])
            if ue:
                out = dict(be)
                for fld in ("zachet_g", "trophy_g", "rare_trophy_g", "rarity"):
                    if ue.get(fld):
                        out[fld] = ue[fld]
                out["source"] = ue.get("source", "user")
                return out
            return be
    return None


def find(name: str | None = None, key: str | None = None) -> dict | None:
    if name and name in merged():
        return merged()[name]
    if key:
        return by_key(key)
    if name:
        for e in merged().values():
            if e["name"] == name:
                return e
    return None


def _limits(e: dict | None) -> dict:
    if not e:
        return {}
    out = {}
    for f in ("zachet_g", "trophy_g", "rare_trophy_g"):
        v = _int_or_none(e.get(f))
        if v:
            out[f] = v
    return out


def grade_of(key: str | None = None, gram: float | None = None, name: str | None = None) -> int:
    """0 未知 / 1 不达标 / 2 达标 / 3 稀有★ / 4 超级稀有◆（口径同原版 fish_grade.grade_of）。"""
    if not gram or gram <= 0:
        return 0
    e = find(name, key)
    if not e:
        return 0
    lim = _limits(e)
    if not lim:
        return 0
    rare = lim.get("rare_trophy_g") or 0
    trophy = lim.get("trophy_g") or 0
    zachet = lim.get("zachet_g") or 0
    if rare and gram >= rare:
        return 4
    if trophy and gram >= trophy:
        return 3
    if zachet and gram >= zachet:
        return 2
    return 1


def grade_label(g: int) -> str:
    return GRADE_LABELS.get(g, "未知")


def rarity_of(e: dict | None) -> str:
    """卡片品级：优先用户表的 rarity，否则按内置俄文稀有度词根翻。"""
    if not e:
        return ""
    r = (e.get("rarity") or "").strip()
    if r:
        return r
    ru = (e.get("rarity_ru") or "").lower()
    if any(w in ru for w in _EPIC_WORDS):
        return "极其罕见"
    if any(w in ru for w in _RARE_WORDS):
        return "罕见"
    if ru:
        return "常见"
    return ""


def weight_text(gram: float | None) -> str:
    if not gram or gram <= 0:
        return ""
    if gram < 1000:
        return f"{int(round(gram))} 克"
    if gram > 9999000:
        return f"{gram / 1e7:.2f}万KG"
    return f"{gram / 1000:.3f} 公斤"


# ---------------- 手工新增 / 编辑 / 删除 ----------------

def save_entry(payload: dict) -> dict:
    """新增或覆盖一条（按 名字 或 原名字 old_name 定位）。返回保存后的条目。"""
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("鱼名不能为空")
    entry = {
        "name": name,
        "key": str(payload.get("key") or "").strip(),
        "zachet_g": _int_or_none(payload.get("zachet_g")),
        "trophy_g": _int_or_none(payload.get("trophy_g")),
        "rare_trophy_g": _int_or_none(payload.get("rare_trophy_g")),
        "rarity": str(payload.get("rarity") or "").strip(),
    }
    with _lock:
        fish = user()
        old = str(payload.get("old_name") or "").strip()
        if old and old != name:
            fish.pop(old, None)
        fish[name] = entry
        save_user(fish)
        # 从陌生鱼列表里移除
        unk = unknown_list()
        if name in unk or (entry["key"] and entry["key"] in unk):
            _save_unknown([u for u in unk if u not in (name, entry["key"])])
    return entry


def delete_entry(name: str) -> bool:
    with _lock:
        fish = user()
        if name not in fish:
            return False
        fish.pop(name)
        save_user(fish)
        return True


def restore_builtin(name: str) -> bool:
    """删掉用户覆盖，恢复成内置值。"""
    return delete_entry(name)


# ---------------- 陌生鱼（未收录） ----------------

def unknown_list() -> list[str]:
    d = _load_json(UNKNOWN_PATH, {}) or {}
    return list(d.get("keys") or [])


def _save_unknown(lst: list[str]):
    _save_json(UNKNOWN_PATH, {"keys": lst, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")})


def note_unknown(species_key: str | None):
    if not species_key:
        return
    if by_key(species_key):
        return
    k = species_key.strip()
    if not k:
        return
    with _lock:
        lst = unknown_list()
        if k not in lst:
            lst.append(k)
            _save_unknown(lst)


def resolve_display(species_key: str | None) -> dict:
    """把内存读到的鱼种 key 解析成卡片要用的信息。"""
    e = by_key(species_key)
    if not e:
        note_unknown(species_key)
        return {"known": False, "name": "未收录", "key": species_key or "",
                "rarity": "", "entry": None}
    return {"known": True, "name": e["name"], "key": species_key, "rarity": rarity_of(e), "entry": e}
