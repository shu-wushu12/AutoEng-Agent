"""TI SLOS068AB 的两张电气特性表。版式变化时停止，避免猜测列含义。"""

import hashlib
import re
from pathlib import Path

import pdfplumber


URL = "https://www.ti.com/lit/ds/symlink/lm358.pdf"
REVISION = "SLOS068AB"
PAGES = {6: ("5.5", ("LM358B", "LM358BA")), 10: ("5.7", ("LM358", "LM358A"))}
NAMES = {"VOS": "输入失调电压", "GBW": "增益带宽积", "SR": "压摆率", "PSRR": "电源抑制比"}


def values_by_column(words, columns):
    """按数值中心点与表头的水平范围对齐，空列保留 None。"""
    values = dict.fromkeys(("min", "typ", "max"))
    for word in words:
        center = (word["x0"] + word["x1"]) / 2
        matches = [key for key, cell in zip(values, columns, strict=True)
                   if cell[0] <= center < cell[2]]
        number = word["text"]
        if (len(matches) != 1 or values[matches[0]] is not None
                or not re.fullmatch(r"[±+–-]?\d+(?:\.\d+)?", number)):
            raise ValueError(f"数值或列边界不明确 {number}")
        values[matches[0]] = number
    if not any(values.values()):
        raise ValueError("参数行没有数值")
    return values


def read_page(page, digest):
    number = page.page_number
    section, parts = PAGES[number]
    text = page.extract_text(y_tolerance=5)
    title = f"{section} Electrical Characteristics: "
    if REVISION not in text or title not in text:
        raise ValueError(f"第 {number} 页不是预期的 {REVISION} 电气特性表")
    heading, rest = text.split(title, 1)[1].split("\n", 1)
    if tuple(re.findall(r"LM\d+[A-Z]*", heading)) != parts:
        raise ValueError("本页型号与解析模板不符")
    defaults = " ".join(rest.split("PARAMETER", 1)[0].split())
    if "25°C" not in defaults or "unless otherwise noted" not in defaults:
        raise ValueError("未确认默认测试条件")
    table = page.find_table()
    if not table:
        raise ValueError("未找到带表格线的参数表")
    rows = table.extract()
    header = [re.sub(r"\(\d+\)", "", v or "") for v in rows[0]]
    if header[-4:] != ["MIN", "TYP", "MAX", "UNIT"]:
        raise ValueError("无法识别数值列表头")
    columns = table.rows[0].cells[-4:-1]
    notes = ""
    if number == 10:
        notes = re.search(r"\(1\) All characteristics.*?All typical values.*?25°C\.", text, re.S)
        if not notes:
            raise ValueError("未识别表下注释")
        notes = " ".join(notes.group().split())

    for i, row in enumerate(rows):
        label = row[0] or ""
        symbol = next((s for s in NAMES if re.search(rf"\b{s}\b", label)), None)
        if not symbol or "drift" in label.lower():
            continue
        # VOS 的参数名单元格跨四行。型号跨两行，温度条件只覆盖本行。
        for j in range(i, i + (4 if symbol == "VOS" else 1)):
            cells = rows[j]
            box = table.rows[j].cells[-4]
            values = values_by_column(page.crop(box).extract_words(), columns)
            fields = {key for key, value in values.items() if value is not None}
            # 两组的温区行都只有 MAX。LM358BA 的 25°C 行也没有 TYP。
            vos_has_typ = j == i or (number == 10 and j == i + 2)
            expected = {"GBW": {"typ"}, "SR": {"typ"},
                        "PSRR": {"typ", "max"} if number == 6 else {"min", "typ"},
                        "VOS": {"typ", "max"} if vos_has_typ else {"max"}}
            if fields != expected[symbol]:
                raise ValueError(f"{symbol} 第 {j + 1} 行数值列与版式不符")
            unit = cells[-1] or row[-1]
            expected_unit = {"VOS": "mV", "SR": "V/µs", "GBW": "MHz",
                             "PSRR": "µV/V" if number == 6 else "dB"}[symbol]
            if unit != expected_unit:
                raise ValueError(f"{symbol} 单位异常 {unit}")
            applies = parts
            temperature = "TA = 25°C"
            condition = row[2 if number == 6 else 1] or ""
            if symbol == "VOS":
                model_row = rows[j - (j - i) % 2]
                part = model_row[2 if number == 6 else 3]
                if part != parts[(j - i) // 2]:
                    raise ValueError("VOS 合并行的型号不匹配")
                applies = (part,)
                condition = "" if number == 6 else condition
                temperature = cells[-5] or temperature
                if (j - i) % 2:
                    if not re.fullmatch(r"TA = [–-]?\d+°C to \+?\d+°C", temperature):
                        raise ValueError("缺少温度范围")
                elif temperature != "TA = 25°C":
                    raise ValueError("默认温度行出现额外条件")
            condition = " ".join(condition.split()).replace("VC M", "VCM")
            if symbol == "SR" and condition.replace(" ", "") != "G=+1":
                raise ValueError("缺少压摆率测试增益")
            if number == 10 and symbol in ("VOS", "PSRR") and "VS =" not in condition:
                raise ValueError("缺少行内供电条件")
            for part in applies:
                yield dict(document=REVISION, sha256=digest, source=URL, page=number,
                           section=section, row=j + 1, part=part, symbol=symbol,
                           parameter=NAMES[symbol], unit=unit, **values,
                           defaults=defaults, temperature=temperature, condition=condition,
                           notes=notes, bbox=list(box))


def parse_pdf(path):
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) < max(PAGES):
            raise ValueError("数据手册缺页")
        rows = [r for n in PAGES for r in read_page(pdf.pages[n - 1], digest)]
    for _, parts in PAGES.values():
        for part in parts:
            symbols = sorted(r["symbol"] for r in rows if r["part"] == part)
            if symbols != ["GBW", "PSRR", "SR", "VOS", "VOS"]:
                raise ValueError(f"{part} 表格记录不完整或重复")
    return rows


def build_cards(rows):
    """一行一个片段。向量用于定位，返回的结构化字段用于复核。"""
    cards = {}
    for r in rows:
        part = r["part"]
        card = cards.setdefault(part, {"part": part, "source": r["source"], "chunks": []})
        limits = "，".join(f"{label} {r[key]} {r['unit']}"
                          for key, label in (("min", "最小"), ("typ", "典型"), ("max", "最大"))
                          if r[key] is not None)
        text = (f"{part} {r['symbol']} {r['parameter']}，{limits}，"
                f"{r['temperature']} {r['condition']}").strip()
        card["chunks"].append({"text": text, "metadata": r})
    return list(cards.values())
