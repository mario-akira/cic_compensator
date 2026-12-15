# Importing files
from .core import FilterManager, CICFIRConfig
from .designer import (design_fir_compensator, cic_response, FILTER_TYPES,
                       group_delay_samples, effective_response)
from .hardware import (generate_verilog, polyphase_decompose, quantize, quantize_coeffs,
                       FixedPointSpec, fixed_point_filter, write_coefficients_txt)
from .simulator import simulate_system, plot_response, print_stats


__version__ = "0.2.0"


__all__ = [
    "FilterManager",
    "CICFIRConfig",
    "FILTER_TYPES",
    "design_fir_compensator",
    "cic_response",
    "group_delay_samples",
    "FixedPointSpec",
    "fixed_point_filter",
    "quantize_coeffs",
    "write_coefficients_txt",
    "generate_verilog",
    "plot_response",
]
