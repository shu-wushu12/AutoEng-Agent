"""仅读取核验过的 TI 模型，厂商文件不随项目分发。"""

import hashlib
from pathlib import Path
from zipfile import ZipFile

MEMBER = "LMx58B_LM2904B_PSpice/lmx58b_lm2904b.lib"
MODEL_SHA256 = "fe8f4aa3ce85692504cc95d50373828b20c7d42fa15aed644b5c13f1576575bb"
PORTS = ".subckt LMX58B_LM2904B IN+ IN- VCC VEE OUT"


def read_model(archive: Path) -> bytes:
    with ZipFile(archive) as package:
        model = package.read(MEMBER)
    if hashlib.sha256(model).hexdigest() != MODEL_SHA256:
        raise ValueError("模型与已核对的版本不同，请重新核查来源和兼容性")
    if PORTS.encode("ascii") not in model.splitlines():
        raise ValueError("模型端口声明不匹配")
    return model
