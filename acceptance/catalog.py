"""Acceptance case catalog: hand-derived golden cases + boundary samples.

Golden stage tuples are literal human-derived oracle values. Field order::

    (x, y, channel, L, T, TL, P, rule, d, u, reconstructed)

``None`` neighbors mean the boundary rule had no such neighbor. These tables
were derived with bare arithmetic (a worksheet outside the repository) and
are compared field-by-field against :mod:`acceptance.reference` traces; the
tiny forged streams are packed directly from the same tables by
:mod:`acceptance.forge`, so the check never reuses the main predictor code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import fixtures
from .reference import ENT_FIXED, ENT_GR, PRED_LEFT, PRED_PAETH


# Stage tuple indices (kept explicit for readability in engine comparisons)
SX, SY, SC = 0, 1, 2
SL, ST, STL = 3, 4, 5
SP, SRULE, SD, SU, SVAL = 6, 7, 8, 9, 10


@dataclass
class GoldenBlock:
    y0: int
    row_count: int
    k: int
    entropy_mode: int
    seeds: list[int]
    stages: list[tuple] = field(default_factory=list)


@dataclass
class Case:
    id: str
    title: str
    description: str
    image: dict
    predictor: int
    entropy: int
    block_rows: int
    origin: str          # "forge-golden" | "main-encode"
    golden: list[GoldenBlock] | None = None
    gui: bool = False
    tags: tuple[str, ...] = ()
    landmarks: list[tuple] | None = None

    def spec(self) -> dict:
        img = self.image
        return {
            "width": img["width"], "height": img["height"],
            "channels": img["channels"], "bits": img["bits"],
            "layout": img["layout"],
        }

    def options(self) -> dict:
        return {"predictor": self.predictor, "entropy": self.entropy,
                "block_rows": self.block_rows}


# --------------------------------------------------------------------------- #
# Case 1: row-tail extreme <-> next-row-head opposite extreme, legal restart
# --------------------------------------------------------------------------- #

wrap_image = fixtures.hand_wrap_image()
wrap_golden = [
    GoldenBlock(0, 1, 0, ENT_GR, [0], [
        (0, 0, 0, None, None, None, 0, "anchor-seed", 0, 0, 0),
        (1, 0, 0, 0, None, None, 0, "left", 10, 20, 10),
        (2, 0, 0, 10, None, None, 10, "left", 118, 236, 128),
        (3, 0, 0, 128, None, None, 128, "left", 127, 254, 255),
    ]),
    GoldenBlock(1, 1, 0, ENT_GR, [0], [
        (0, 1, 0, None, None, None, 0, "anchor-seed", 0, 0, 0),
        (1, 1, 0, 0, None, None, 0, "left", 200, 400, 200),
        (2, 1, 0, 200, None, None, 200, "left", -199, 397, 1),
        (3, 1, 0, 1, None, None, 1, "left", -1, 1, 0),
    ]),
    GoldenBlock(2, 1, 0, ENT_GR, [255], [
        (0, 2, 0, None, None, None, 255, "anchor-seed", 0, 0, 255),
        (1, 2, 0, 255, None, None, 255, "left", -255, 509, 0),
        (2, 2, 0, 0, None, None, 0, "left", 64, 128, 64),
        (3, 2, 0, 64, None, None, 64, "left", 0, 0, 64),
    ]),
]

CASE_WRAP_RESTART = Case(
    id="hand_wrap_restart",
    title="行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden）",
    description=(
        "4×3 C1 B8：每行尾是极值 255/0，下一行首是对侧极值 0/255；"
        "block_rows=1 使每行成为带种子的独立重启块，跨边界回绕差不进入残差。"
        "码流由手工 stage 表经独立锻造器生成，三份阶段值逐点核对。"
    ),
    image=wrap_image, predictor=PRED_LEFT, entropy=ENT_GR, block_rows=1,
    origin="forge-golden", golden=wrap_golden, gui=True,
    tags=("hand-derived", "wraparound", "legal-restart", "first-row", "extreme-diff"),
)

# --------------------------------------------------------------------------- #
# Case 2: all-black 2x2 B1 — pixel hash collision decision
# --------------------------------------------------------------------------- #

black_image = fixtures.hand_black_image()
black_golden = [
    GoldenBlock(0, 2, 0, ENT_GR, [0], [
        (0, 0, 0, None, None, None, 0, "anchor-seed", 0, 0, 0),
        (1, 0, 0, 0, None, None, 0, "paeth-fallback-left", 0, 0, 0),
        (0, 1, 0, None, 0, None, 0, "paeth-fallback-top", 0, 0, 0),
        (1, 1, 0, 0, 0, 0, 0, "paeth", 0, 0, 0),
    ]),
]

CASE_BLACK_COLLISION = Case(
    id="hand_black_collision",
    title="全黑 2×2·1bit · 像素哈希相等的引用决策（手工 golden）",
    description=(
        "全黑小样在任意预测模式/模式位翻转后像素 SHA256 与内容 CRC 都相等；"
        "验收不得只靠像素哈希，必须在“继续预测”与“拒绝引用”之间按阶段/出处"
        "证据作出显式选择。"
    ),
    image=black_image, predictor=PRED_PAETH, entropy=ENT_GR, block_rows=2,
    origin="forge-golden", golden=black_golden, gui=True,
    tags=("hand-derived", "black-hash-collision", "decision-policy"),
)

# --------------------------------------------------------------------------- #
# Case 3: interleaved 3-channel 16-bit hand table, fixed-width entropy
# --------------------------------------------------------------------------- #

il16_image = fixtures.hand_interleaved16_image()
il16_golden = [
    GoldenBlock(0, 2, 0, ENT_FIXED, [0, 65535, 1234], [
        (0, 0, 0, None, None, None, 0, "anchor-seed", 0, 0, 0),
        (0, 0, 1, None, None, None, 65535, "anchor-seed", 0, 0, 65535),
        (0, 0, 2, None, None, None, 1234, "anchor-seed", 0, 0, 1234),
        (1, 0, 0, 0, None, None, 0, "left", 32768, 65536, 32768),
        (1, 0, 1, 65535, None, None, 65535, "left", -65535, 131069, 0),
        (1, 0, 2, 1234, None, None, 1234, "left", 4444, 8888, 5678),
        (2, 0, 0, 32768, None, None, 32768, "left", 32767, 65534, 65535),
        (2, 0, 1, 0, None, None, 0, "left", 1, 2, 1),
        (2, 0, 2, 5678, None, None, 5678, "left", 59857, 119714, 65535),
        (0, 1, 0, None, 0, None, 0, "left-fallback-top", 65535, 131070, 65535),
        (0, 1, 1, None, 65535, None, 65535, "left-fallback-top", -65534, 131067, 1),
        (0, 1, 2, None, 1234, None, 1234, "left-fallback-top", -1234, 2467, 0),
        (1, 1, 0, 65535, 32768, 0, 65535, "left", -65535, 131069, 0),
        (1, 1, 1, 1, 0, 65535, 1, "left", 65534, 131068, 65535),
        (1, 1, 2, 0, 5678, 1234, 0, "left", 65535, 131070, 65535),
        (2, 1, 0, 0, 65535, 32768, 0, "left", 1000, 2000, 1000),
        (2, 1, 1, 65535, 1, 0, 65535, "left", -32767, 65533, 32768),
        (2, 1, 2, 65535, 65535, 5678, 65535, "left", -65493, 130985, 42),
    ]),
]

CASE_INTERLEAVED16 = Case(
    id="hand_interleave_b16",
    title="三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden）",
    description=(
        "每通道独立函数含 0/65535 相邻；像素交错顺序下通道步长错误会立即串道；"
        "残差映射值最大 131070 需 17 位，用固定 B+1 熵路径逐阶段核对。"
    ),
    image=il16_image, predictor=PRED_LEFT, entropy=ENT_FIXED, block_rows=2,
    origin="forge-golden", golden=il16_golden, gui=True,
    tags=("hand-derived", "channel-interleave", "bit-width-boundary", "fixed-entropy"),
)

# --------------------------------------------------------------------------- #
# Additional GUI / catalog samples (main-encoded, independently re-decoded)
# --------------------------------------------------------------------------- #

CASE_EXTREME_PAIRS8 = Case(
    id="extreme_pairs_b8",
    title="2×2·8bit 最小/最大棋盘相邻",
    description="[0,255,255,0]，Paeth + GR，block_rows=1 两块；覆盖 ±255 差分。",
    image=fixtures.hand_extreme_pairs(8), predictor=PRED_PAETH, entropy=ENT_GR,
    block_rows=1, origin="main-encode", gui=True,
    tags=("extreme-diff", "bit-width-boundary"),
)

big16 = fixtures.boundary_large_16()
CASE_BIG_BOUNDARY16 = Case(
    id="big_boundary_b16",
    title="大样本 192×96×3·16bit 位宽边界与行回绕",
    description=(
        "每行行尾恰为 65535、下一行首恰为 0；含显式 min/max 相邻地标、"
        "三通道不同结构与乘法混合通道；Paeth/GR/8 行块共 12 块，用于条带边界、"
        "流式切断与开销/压缩率记录。"
    ),
    image=big16, predictor=PRED_PAETH, entropy=ENT_GR, block_rows=8,
    origin="main-encode", gui=True, tags=("large", "bit-width-boundary",
                                          "wraparound", "strip-boundary"),
    landmarks=big16["landmarks"],
)

chan4_12 = fixtures.boundary_chan4_b12()
CASE_CHAN4_B12 = Case(
    id="interleave_chan4_b12",
    title="48×32×4·12bit 四通道交错",
    description="四通道各自确定函数，核对通道交错与 12 位容器边界。",
    image=chan4_12, predictor=PRED_PAETH, entropy=ENT_GR, block_rows=4,
    origin="main-encode", gui=True, tags=("large", "channel-interleave",
                                          "bit-width-boundary"),
)

big64 = fixtures.boundary_b64()
CASE_BIG_B64 = Case(
    id="big_boundary_b64",
    title="大样本 48×16·64bit 全位宽边界（仅验收/CLI）",
    description="显式 0/2^64-1 相邻加确定性 64 位序列；JS 界面不支持 64 位，故不进 GUI。",
    image=big64, predictor=PRED_LEFT, entropy=ENT_GR, block_rows=4,
    origin="main-encode", gui=False, tags=("large", "bit-width-boundary", "b64"),
)

CASES: list[Case] = [
    CASE_WRAP_RESTART,
    CASE_BLACK_COLLISION,
    CASE_INTERLEAVED16,
    CASE_EXTREME_PAIRS8,
    CASE_BIG_BOUNDARY16,
    CASE_CHAN4_B12,
    CASE_BIG_B64,
]

CASES_BY_ID: dict[str, Case] = {c.id: c for c in CASES}
GUI_CASES: list[Case] = [c for c in CASES if c.gui]


def golden_blocks_to_forge(case: Case) -> list:
    """Convert a case's hand golden blocks into ForgeBlock list."""
    from .forge import ForgeBlock

    if case.golden is None:
        return []
    blocks = []
    for gb in case.golden:
        us = [stage[SU] for stage in gb.stages]
        blocks.append(ForgeBlock(
            index=len(blocks), y0=gb.y0, row_count=gb.row_count, k=gb.k,
            seeds=list(gb.seeds), us=us, entropy_mode=gb.entropy_mode,
        ))
    return blocks
