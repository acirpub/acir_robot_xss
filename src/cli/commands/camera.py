from pathlib import Path

from ..models import CommandResult


def run(ctx):
    args = ctx.args
    if args.save:
        import cv2
        frame = ctx.client.camera_frame(args.timeout)
        path = Path(args.save).expanduser().resolve()
        if not cv2.imwrite(str(path), frame.image):
            raise OSError(f"无法保存图像：{path}")
        return CommandResult(message=f"图像已保存：{path}", data={"path": path, "sequence": frame.sequence})
    import cv2
    for frame in ctx.client.camera_frames(args.timeout):
        cv2.imshow("xiaosuansuan camera", frame.image)
        if cv2.waitKey(1) & 0xff in (27, ord("q")):
            break
    cv2.destroyAllWindows()
    return CommandResult(message="摄像机预览已关闭")
