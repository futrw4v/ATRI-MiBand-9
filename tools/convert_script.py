#
# 将Steam多语言版的剧本转换为纯文本
#
import os
import json
import traceback
import sys

from enum import IntEnum


class EventType(IntEnum):
    LABEL = 0  # 标签/跳转点 [0, "label_name"]
    CHAPTER_TITLE = 1  # 章节标题 [1, "章节标题"]
    BACKGROUND = 2  # 背景切换 [2, "bg_name"]
    DIALOGUE = 3  # 对话 [3, "说话人", "内容", [立绘列表]] # 立绘列表可空
    SELECT = 4  # 选项 [4, [["文字", "跳转", "表达式"]]]
    EV = 5  # 事件 CG [5, "ev_img_name"]
    NEXT = 6  # 跳转至（下一章？） [6, "target_label"]
    QUAKE = 7  # 震动，在屏幕震动与音效时调用 [7, duration] # 时长为毫秒
    FADE = 8  # 渐变转场 [8, duration] # 时长为毫秒
    CUTIN = 9  # 物品/道具 [9, "item*"]
    MASK = 10  # 滤镜/遮罩/色块 [10, "mask_*"]


def classify_event_image(img_name):
    """根据文件名分类ev图片为CG、道具、滤镜遮罩"""
    if not img_name:
        return EventType.EV, img_name

    img_lower = img_name.lower()

    # 道具 -> CUTIN（9）
    if img_lower.startswith(("item", "waku", "clip")):
        return EventType.CUTIN, img_name

    # 滤镜 / 遮罩 / 色块 -> MASK（10）
    elif img_lower.startswith(("mask", "bgi_", "lay_", "color")) or any(
        kw in img_lower for kw in ["ノイズ", "泡", "烟", "色"]
    ):
        return EventType.MASK, img_name

    # 默认为剧情 CG -> EV (5)
    return EventType.EV, img_name


def parse_selects(selects):
    """解析选项"""
    if not (selects and isinstance(selects, list)):
        return None

    selects_list = []

    for selectItem in selects:
        if not isinstance(selectItem, dict):
            continue

        # 选项原始文本，为日文
        option_text = selectItem.get("text", "")

        # 获取语言列表提取简中选项，将原始文本赋值为中文
        lang_list = selectItem.get("language")
        if isinstance(lang_list, list) and len(lang_list) >= 3:
            sc_dict = lang_list[2]  # Index 2 为简中字典

            if isinstance(sc_dict, dict) and "text" in sc_dict:
                option_text = sc_dict.get("text") or option_text

        # 提取 target 或 tag
        target = selectItem.get("target") or selectItem.get("tag") or ""

        exp = selectItem.get("exp") or ""

        # 如果不为空且不以 * 开头，则强制补上，有时target与实际节点有偏差
        if target and not target.startswith("*"):
            target = "*" + target

        selects_list.append([option_text, target, exp])

    return [EventType.SELECT, selects_list] if selects_list else None

def to_arrays(raw_data):
    output = []

    # 状态记录
    last_bg = None
    last_character_state = None
    last_title = None
    last_ev = None

    # 获取scenes场景列表
    scenes = raw_data.get("scenes", []) if isinstance(raw_data, dict) else []

    # 遍历每个场景
    for scene in scenes:
        # 标签/跳转点 -> [1, "label_name"]
        if "label" in scene and scene["label"]:
            output.append([EventType.LABEL, scene["label"]])

        # 提取章节标题 -> [0, "章节标题"]
        # 原始的标题，格式为["JP", "EN", "简中", "繁中"]
        title_raw = scene.get("title")
        if title_raw:
            title_zh = (
                title_raw[2]
                if isinstance(title_raw, list) and len(title_raw) >= 3
                else str(title_raw)
            )
            if title_zh and title_zh != last_title:
                output.append([EventType.CHAPTER_TITLE, title_zh])
                last_title = title_zh

        # 解析每个场景下的lines
        lines = scene.get("lines", [])
        texts = scene.get("texts", [])
        text_index = 0

        for line in lines:
            if isinstance(line, int):
                if text_index < len(texts):
                    text_data = texts[text_index]
                    text_index += 1
                    speaker = ""
                    message = ""

                    # 读取原始文本并提取
                    # Example:
                    # [null, null, [[说话人, 日文], [说话人, 英文], [说话人, 简中], [说话人, 繁中]]]
                    if (
                        len(text_data) > 2
                        and isinstance(text_data[2], list)
                        and len(text_data[2]) >= 3
                    ):
                        # 获取简中块
                        zh_cn_block = text_data[2][2]
                        if isinstance(zh_cn_block, list):
                            if len(zh_cn_block) >= 2:
                                speaker = zh_cn_block[0] or ""
                                message = zh_cn_block[1] or ""
                            elif len(zh_cn_block) == 1:
                                message = zh_cn_block[0] or ""

                    # 画面与指令字典
                    command_dict = text_data[5] if len(text_data) > 5 else {}
                    current_characters = []

                    # 读取画面与指令字典，提取背景 立绘信息
                    if isinstance(command_dict, dict):
                        trans_info = command_dict.get("trans")
                        # 渐变专场 -> [8, duration]
                        if isinstance(trans_info, dict):
                            method = trans_info.get("method", "crossfade")
                            time_ms = int(trans_info.get("time", 500) or 500)
                            output.append([EventType.FADE, method, time_ms])

                        for cmd in command_dict.get("data", []):
                            if not isinstance(cmd, list) or len(cmd) < 3:
                                continue

                            cmd_type = cmd[1]
                            params = cmd[2] or {}

                            # 读取背景
                            if cmd_type == "stage":
                                current_bg = (
                                    params.get("redraw", {})
                                    .get("imageFile", {})
                                    .get("file")
                                )

                                # 处理与写入背景切换 -> [2, "bg_name"]
                                if current_bg and current_bg != last_bg:
                                    output.append([EventType.BACKGROUND, current_bg])
                                    last_bg = current_bg

                            # 事件
                            if cmd_type == "event":
                                current_ev_img = (
                                    params.get("redraw", {})
                                    .get("imageFile", {})
                                    .get("file")
                                )

                                # 处理与写入EV -> [5, "ev_name"]
                                if current_ev_img and current_ev_img != last_ev:
                                    event_enum, img_name = classify_event_image(
                                        current_ev_img
                                    )
                                    output.append([event_enum, img_name])
                                    last_ev = current_ev_img

                            # 立绘
                            if cmd_type in ["character", "bu"]:
                                if params.get("showmode") == 0:
                                    continue

                                name = params.get("name")
                                redraw = params.get("redraw", {})
                                opts = redraw.get("imageFile", {}).get("options", {})
                                if name:
                                    # 立绘数组: [姓名, 位置, 表情, 服装]
                                    current_characters.append(
                                        [
                                            name,
                                            redraw.get("posName", "中"),
                                            opts.get("face", ""),
                                            opts.get("dress", ""),
                                        ]
                                    )

                            if cmd_type == "se":
                                replay_dict = params.get("replay")
                                if isinstance(replay_dict, dict):
                                    se_file = replay_dict.get("filename")
                                    if se_file:
                                        output.append([EventType.QUAKE, 80])
                    # 处理对话
                    character_to_save = None
                    if current_characters != last_character_state:
                        character_to_save = current_characters
                        last_character_state = current_characters

                    # 只有当有说话人、有话或者立绘变了才写入文件 -> [3, "说话人", "内容", [立绘列表](可空)]
                    if speaker or message or character_to_save is not None:
                        dialog = [EventType.DIALOGUE, speaker, message]
                        # 只在有立绘时在对话尾部附加
                        if character_to_save is not None:
                            dialog.append(character_to_save)

                        output.append(dialog)

            elif isinstance(line, list) and len(line) > 0:
                cmd_type = line[0]

                # 在原位置插入震动
                if cmd_type == "quake":
                    time_ms = 300
                    if "time" in line:
                        idx = line.index("time")
                        if idx + 1 < len(line):
                            time_ms = int(line[idx + 1])
                    output.append([EventType.QUAKE, time_ms])

        # 处理选项 -> [4, [["文字", "跳转", "表达式"]]]
        selects = scene.get("selects", [])
        if selects:
            select_evt = parse_selects(selects)
            if select_evt:
                output.append(select_evt)

        # 处理跳转 -> [5, "target_label"]
        nexts = scene.get("nexts", [])
        if nexts and isinstance(nexts, list):
            for line in nexts:
                target = line.get("target") or line.get("tag")

                if target:
                    # 与上文一致强制补上 *
                    if not target.startswith("*"):
                        target = "*" + target

                    output.append([EventType.NEXT, target])
                    break

    return output


def batch_process():
    input_dir, output_dir = get_args()
    if not input_dir or not output_dir:
        return
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    # 遍历输入文件夹
    for root, _, files in os.walk(input_dir):
        for file in files:
            # 忽略resx.json结尾与非.json结尾的文件
            if file.endswith("resx.json") or not file.endswith(".json"):
                continue

            # 忽略特定文件
            ignoreList = ["charvoice", "classlist", "scenelist"]
            skip_file = False
            for ignore in ignoreList:
                if ignore in file:
                    print(f"跳过: {file}")
                    skip_file = True
                    break
            if skip_file:
                continue

            # 构建输入输出文件路径，为后缀拼上txt
            input_file_path = os.path.join(root, file)
            output_file_path = os.path.join(
                output_dir, os.path.splitext(file)[0] + ".txt"
            )

            try:
                with open(input_file_path, "r", encoding="utf-8") as f:
                    raw_data = json.load(f)

                compact_data = to_arrays(raw_data)

                # 压缩与写入文件
                with open(output_file_path, "w", encoding="utf-8") as f:
                    json.dump(
                        compact_data, f, ensure_ascii=False, separators=(",", ":")
                    )

                print(f"转换成功: {file}")
            except Exception:
                print(f"转换失败: {file}\n{traceback.format_exc()}")


def get_args():
    # 获取命令行参数
    if len(sys.argv) < 3 or len(sys.argv) > 5:
        print("用法：python convert_script.py <输入路径> <输出路径>")
        return None, None

    # 处理路径参数，去除多余的引号和空格
    input_dir = sys.argv[1].strip().strip('"')
    output_dir = sys.argv[2].strip().strip('"')
    return input_dir, output_dir


if __name__ == "__main__":
    batch_process()
