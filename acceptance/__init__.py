"""Independent acceptance package: second decoder, fixtures, mutations, reports.

The decode reference in :mod:`acceptance.reference` is structurally separate
from :mod:`intimg`; :mod:`acceptance.forge` builds IIC1 bytes directly from
hand-derived stage tables with its own bit packer and CRC; the engine runs
stage-by-stage acceptance checks, controlled mutations, block-isolation and
resource-bounded corruption probes and emits recomputable reports.
"""

__version__ = "1.0.0-acceptance"
SEED_SCHEMA = "iic-acceptance-seed/1"
