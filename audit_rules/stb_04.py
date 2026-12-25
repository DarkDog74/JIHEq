from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Mapping

from core.model_client import (
    ModelCallError,
    ModelNotConfiguredError,
    chat_with_images as _chat_with_images,
    extract_json_object,
)

from .model_support import (
    StagedImageExpiredError,
    call_record,
    failed_result,
    passed_result,
    resolve_staged_image,
)
from .registry import register_rule


_PROMPT_TEMPLATE = """你是报告盖章核验员。下面是网络安全三同步报告图片，共 {count} 张。
只判断报告是否盖章，不核验盖章单位，不要求印文包含任何指定单位名称。
遍历完整报告页，检查落款区域及其他位置。印章可以是不同颜色、形状或电子印章。
能确认存在印章，即使单位文字模糊或被正文遮挡，也应判断有章。
红色标题、普通图标、手写签名和打印的“盖章处”不能当作印章。
图片损坏、分辨率不足或遮挡导致连有无印章都无法确认时，返回 null，不要猜测。
只输出一个 JSON 对象：
{{"发现印章": <true、false或null>, "印章位置": "<页码及位置>", "印文": "<可辨认则填写，否则留空>", "依据": "<盖章证据或无法确认的原因，80字以内>"}}"""


def _create_stamp_detail_images(
    image_paths: list[Path], output_dir: Path
) -> list[Path]:
    """按红色像素自动裁出印章区域并放大，原图不修改。"""
    import cv2
    import numpy as np

    output_dir.mkdir(parents=True, exist_ok=True)
    details: list[Path] = []
    for index, source in enumerate(image_paths, start=1):
        try:
            encoded = np.fromfile(str(source), dtype=np.uint8)
            image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
        except (OSError, ValueError):
            continue
        if image is None or image.size == 0:
            continue

        blue = image[:, :, 0].astype(np.int16)
        green = image[:, :, 1].astype(np.int16)
        red = image[:, :, 2].astype(np.int16)
        mask = (red >= 120) & (red - green >= 30) & (red - blue >= 25)
        y_coordinates, x_coordinates = np.nonzero(mask)
        minimum_red_pixels = max(50, round(image.shape[0] * image.shape[1] * 0.00005))
        if len(x_coordinates) < minimum_red_pixels:
            continue

        x_start, x_end = int(x_coordinates.min()), int(x_coordinates.max())
        y_start, y_end = int(y_coordinates.min()), int(y_coordinates.max())
        width = x_end - x_start + 1
        height = y_end - y_start + 1
        padding_x = max(30, width // 4)
        padding_y = max(30, height // 4)
        left = max(0, x_start - padding_x)
        right = min(image.shape[1], x_end + padding_x + 1)
        top = max(0, y_start - padding_y)
        bottom = min(image.shape[0], y_end + padding_y + 1)
        crop = image[top:bottom, left:right]
        if crop.size == 0:
            continue

        longest_side = max(crop.shape[:2])
        scale = min(4.0, max(1.0, 1500 / longest_side))
        if scale > 1.0:
            crop = cv2.resize(
                crop,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_LANCZOS4,
            )
        destination = output_dir / f"stamp-detail-{index:03d}.png"
        success, payload = cv2.imencode(".png", crop)
        if not success:
            continue
        payload.tofile(str(destination))
        details.append(destination)
    return details


@register_rule("STB-04", required_fields=("has_images", "图片文件"), uses_model=True)
def audit_stb_04(fields: Mapping[str, Any]) -> dict[str, Any]:
    # 只判断印章是否存在；不可读取图片不等于确认未盖章。
    if not fields.get("has_images"):
        return failed_result(
            "STB-04",
            ["三同步报告无图片，无法核验是否盖章"],
            "三同步报告无图片，需人工核验盖章情况",
            review_required=True,
        )

    staged = [item for item in (fields.get("图片文件") or []) if isinstance(item, Mapping)]
    if not staged:
        return failed_result(
            "STB-04",
            ["三同步报告声明存在图片，但提取阶段未记录图片文件路径"],
            "无法核验印章：图片文件路径缺失",
            review_required=True,
        )
    try:
        image_paths = [resolve_staged_image(entry) for entry in staged]
    except StagedImageExpiredError as error:
        return failed_result(
            "STB-04", [str(error)], "三同步报告图片路径已失效，无法核验印章", review_required=True
        )

    from .registry import prompt_override
    prompt = (prompt_override.get() or _PROMPT_TEMPLATE).format(count=len(image_paths))
    with tempfile.TemporaryDirectory(prefix="stb04-stamp-detail-") as directory:
        detail_paths = _create_stamp_detail_images(image_paths, Path(directory))
        model_images = image_paths + detail_paths
        if detail_paths:
            prompt += (
                f"\n\n辅助图说明：前 {len(image_paths)} 张是完整报告页，"
                f"后 {len(detail_paths)} 张是从对应原图自动截取并放大的红色印章区域。"
                "放大图不是新报告，请结合原图定位，放大图仅辅助判断印章是否存在，不核验盖章单位。"
            )
        reply = None
        try:
            reply = _chat_with_images(prompt, model_images, max_tokens=2048)
            payload = extract_json_object(reply.text)
        except (ModelNotConfiguredError, ModelCallError) as error:
            return failed_result(
                "STB-04",
                [f"模型调用失败：{error}"],
                "无法核验印章：模型调用失败",
                review_required=True,
                call_records=[call_record(prompt, reply, error=error)],
            )

    record = [call_record(prompt, reply)]
    # 旧字段只作已有模型适配；新提示词和结论不核验单位文字。
    found = payload.get("发现印章", payload.get("发现红色印章"))
    detail = {
        "模型依据": payload.get("依据"),
        "图片数量": len(image_paths),
        "印章放大图数量": len(detail_paths),
        "发现印章": found,
        "发现红色印章": payload.get("发现红色印章"),
        "印章位置": payload.get("印章位置"),
        "印文": payload.get("印文", payload.get("红色印文")),
        "红色印文": payload.get("红色印文"),
    }
    if found is True:
        return passed_result(
            "STB-04", f"三同步报告已盖章（{payload.get('依据') or '识别到印章'}）",
            call_records=record, **detail,
        )
    if found is False:
        return failed_result(
            "STB-04", [f"三同步报告图片中未见印章（{payload.get('依据') or '识别结果为无章'}）"],
            "未在三同步报告图片中识别到印章", call_records=record, **detail,
        )
    return failed_result(
        "STB-04", [str(payload.get("依据") or "模型未给出明确的有章/无章结论")],
        "无法确认三同步报告是否盖章，需人工校核",
        review_required=True, call_records=record, **detail,
    )
