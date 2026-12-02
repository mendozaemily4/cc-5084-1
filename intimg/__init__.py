"""IIC1: lossless compressor for high bit-depth integer images.

Pure standard-library implementation. The codec path is:

    integer samples
      -> neighborhood prediction (wide Python int arithmetic)
      -> signed residual mapping (bijective zigzag)
      -> per-block Golomb-Rice entropy coding (or fixed-width fallback)
      -> length/CRC-protected chunk container (IIC1)

The package also provides a command line (``python -m intimg.cli``) and a
browser-based comparison/inspection window (``python -m intimg.cli gui``).
"""

from .codec import (
    DecodeResult,
    EncodeOptions,
    EncodeReport,
    decode_bytes,
    decode_chunks,
    decode_reader,
    encode_image,
)
from .errors import (
    ChecksumError,
    FormatError,
    InputLengthError,
    IntImgError,
    SpecError,
    TruncatedStreamError,
    VerificationError,
)
from .model import (
    ENT_GR,
    ENT_RAW,
    LAYOUT_PLANE,
    LAYOUT_PIXEL,
    PRED_AVG,
    PRED_LEFT,
    PRED_NONE,
    PRED_PAETH,
    PRED_TOP,
    Image,
)

__all__ = [
    "DecodeResult",
    "EncodeOptions",
    "EncodeReport",
    "decode_bytes",
    "decode_chunks",
    "decode_reader",
    "encode_image",
    "Image",
    "LAYOUT_PIXEL",
    "LAYOUT_PLANE",
    "PRED_NONE",
    "PRED_LEFT",
    "PRED_TOP",
    "PRED_PAETH",
    "PRED_AVG",
    "ENT_GR",
    "ENT_RAW",
    "IntImgError",
    "SpecError",
    "FormatError",
    "TruncatedStreamError",
    "ChecksumError",
    "VerificationError",
    "InputLengthError",
]

__version__ = "1.0.0"

MAGIC = b"IIC1"
FORMAT_VERSION = 1
