"""Exception hierarchy for the IIC1 integer image codec."""


class IntImgError(Exception):
    """Base class for every error raised by the integer image toolkit."""


class SpecError(IntImgError):
    """Image specification is invalid (dimensions, channels, bit width, ...)."""


class InputLengthError(IntImgError):
    """A raw input file has a length that does not match its specification."""


class FormatError(IntImgError):
    """The IIC1 bitstream is malformed (bad magic, fields, chunk structure)."""


class TruncatedStreamError(FormatError):
    """The stream ends before a declared field or chunk has been fully read."""


class ChecksumError(FormatError):
    """A chunk CRC or the sample-content CRC does not match."""


class VerificationError(IntImgError):
    """Decoded samples failed post-decode verification (range or content hash)."""
