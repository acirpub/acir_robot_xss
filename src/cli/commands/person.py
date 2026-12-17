"""Manage local enrollment. Never send a photo through ROS or open the camera."""
import os
from pathlib import Path

from ...intelligence.perception.vision import FacePerceptionConfig
from ...intelligence.perception.vision.face_recognition import (
    Encoder, FaceRecognitionConfig, PersonStore,
)
from ..models import CommandResult


def _summary(profile):
    return dict(id=profile.id, name=profile.name, salutation=profile.salutation,
                enabled=profile.enabled, photos=len(profile.photos))


def run(ctx):
    args = ctx.args
    action = args.person_action
    config = FaceRecognitionConfig.from_yaml()
    store = PersonStore(config)
    if action == "list":
        return CommandResult(data=[_summary(p) for p in store.profiles()])
    if action == "remove":
        store.remove(args.person_id)
        return CommandResult(message=f"已删除本机人员档案及登记副本 {args.person_id}")
    detection = FacePerceptionConfig.from_yaml()
    if action == "reload":
        count = 0
        try:
            if any(p.enabled for p in store.profiles()):
                count = len(store.gallery(Encoder(config, detection, cpu=True)))
        finally:
            # Also invalidate stale identity matches after a broken manual edit.
            store.notify()
        return CommandResult(message=f"已校验 {count} 份启用档案，并写入重载通知")
    base = Path(os.environ.get("XSS_CLI_CALLER_DIR", "."))
    append = action == "add-photo"
    files = [args.photo] if append else args.photo
    paths = [base / Path(path).expanduser() for path in files]
    options = {} if append else dict(
        name=args.name, salutation=args.name if args.salutation is None else args.salutation)
    profile = store.register(args.person_id, paths, Encoder(config, detection, cpu=True),
                             append=append, **options)
    message = "已保存本机档案并写入重载通知"
    if not config.enabled or detection.backend != "buffalo_s":
        message += "。当前视觉配置未开启 buffalo_s 身份识别"
    return CommandResult(message=message, data=_summary(profile))
