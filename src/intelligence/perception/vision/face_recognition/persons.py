"""Local person profiles. The robot CLI and the vision process share this directory."""
from dataclasses import asdict, dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import uuid
from zipfile import BadZipFile

import numpy as np
import yaml

from .model import unit


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise ValueError("人员 ID 需使用字母、数字、下划线或短横线，首位为字母或数字")
    return value


def _atomic(path, data):
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    salutation: str
    photos: list[str]
    enabled: bool = True

    def __post_init__(self):
        _identifier(self.id)
        for value in (self.name, self.salutation):
            if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 64:
                raise ValueError("姓名、称呼必须是非空的单行文字，最多 64 个字符")
        if type(self.enabled) is not bool or not isinstance(self.photos, list) or not self.photos:
            raise ValueError("Expected enabled flag and a nonempty photos list")
        for photo in self.photos:
            if not isinstance(photo, str) or not re.fullmatch(r"[\w -]+\.(?:jpg|jpeg|png)", photo, re.I):
                raise ValueError("照片必须是人员目录下的 JPG 或 PNG 文件")


class PersonStore:
    def __init__(self, config):
        self.root = Path(config.persons_dir).expanduser().resolve()
        self.cache = config.cache_embeddings
        self.threshold = config.similarity_threshold

    def directory(self, key):
        folder = self.root / _identifier(key)
        if folder.is_symlink() or folder.resolve().parent != self.root:
            raise ValueError("Invalid person directory")
        return folder

    def revision(self):
        try:
            return (self.root / ".revision").read_bytes()
        except FileNotFoundError:
            return b""

    def notify(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        _atomic(self.root / ".revision", uuid.uuid4().bytes)

    def read(self, key):
        folder = self.directory(key)
        path = folder / "profile.yaml"
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"未找到人员档案 {key}")
        values = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        if not isinstance(values, dict):
            raise ValueError(f"无效人员档案 {key}")
        person = Profile(**values)
        if person.id != key:
            raise ValueError("人员 ID 和目录名不一致")
        return person

    def profiles(self):
        return [self.read(path.parent.name) for path in sorted(self.root.glob("*/profile.yaml"))]

    def _photo(self, profile, name):
        path = self.directory(profile.id) / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"无效登记照片 {name}")
        return path

    def _build(self, profile, encoder, extra=None):
        folder = self.directory(profile.id)
        cache = folder / ".features.npz"
        photos = [(extra[name] if extra and name in extra else self._photo(profile, name).read_bytes())
                  for name in profile.photos]
        key = hashlib.sha256(encoder.fingerprint.encode())
        key.update(str(self.threshold).encode())
        for data in photos:
            key.update(hashlib.sha256(data).digest())
        digest = key.hexdigest()
        if self.cache and cache.is_file() and not cache.is_symlink():
            try:
                with np.load(cache, allow_pickle=False) as saved:
                    if saved["digest"].item() == digest:
                        return unit(saved["feature"]), None
            except (ValueError, KeyError, OSError, EOFError, BadZipFile, TypeError):
                pass
        vectors = [unit(encoder.photo(data)) for data in photos]
        if any(float(vectors[0] @ v) < self.threshold for v in vectors[1:]):
            raise ValueError("同一人员的照片匹配度过低，请检查是否为同一人")
        feature = unit(np.mean(vectors, axis=0))
        buf = io.BytesIO()
        if self.cache:
            np.savez(buf, digest=digest, feature=feature)
        return feature, buf.getvalue()

    def _cache(self, key, data):
        if data is None:
            return
        path = self.directory(key) / ".features.npz"
        if self.cache:
            _atomic(path, data)
        else:
            path.unlink(missing_ok=True)

    def gallery(self, encoder):
        gallery = {}
        for profile in self.profiles():
            if profile.enabled:
                feature, data = self._build(profile, encoder)
                self._cache(profile.id, data)
                gallery[profile.id] = feature
        return gallery

    def register(self, key, photos, encoder, *, name=None, salutation=None, append=False):
        folder = self.directory(key)
        if append:
            old = self.read(key)
            names = old.photos.copy()
            name, salutation, enabled = old.name, old.salutation, old.enabled
        else:
            if folder.exists():
                raise ValueError("人员已存在，请改用 add-photo")
            names, enabled = [], True
        extra = {}
        for source in photos:
            path = Path(source).expanduser()
            filename = f"{len(names) + 1:02d}{path.suffix.lower()}"
            if (folder / filename).exists() or (folder / filename).is_symlink():
                raise ValueError(f"照片文件已存在 {filename}")
            names.append(filename)
            extra[filename] = path.read_bytes()
        profile = Profile(key, name, salutation, names, enabled)
        _, cache = self._build(profile, encoder, extra)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not append:
            folder.mkdir(mode=0o700)
        for filename, data in extra.items():
            _atomic(folder / filename, data)
        self._cache(key, cache)
        _atomic(folder / "profile.yaml", yaml.safe_dump(asdict(profile), allow_unicode=True,
                                                        sort_keys=False).encode())
        self.notify()
        return profile

    def remove(self, key):
        profile = self.read(key)
        folder = self.directory(key)
        paths = [folder / f for f in set(profile.photos) | {"profile.yaml", ".features.npz"}]
        if any(p.is_symlink() or p.is_dir() for p in paths):
            raise ValueError("人员档案含有异常链接或目录，已取消删除")
        for path in paths:
            path.unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()
        self.notify()
