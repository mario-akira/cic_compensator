# CIC + FIR Filter Design Tool
---
## 📖 Overview
This project aims to study Python library creation with AI help.
The tool assists in **designing and simulating multi-phase FIR compensation filters** for CIC filters.

It allows you to:
- Parameterize the CIC filter design.
- Design the corresponding FIR filter in three flavours: **linear phase**, **minimum phase** or **zero phase**.
- Simulate the designed filters (frequency response and start-up transient).
- Quantize the coefficients and choose the **coefficient, input and output word widths**.
- Export a **Verilog** decimating FIR or a **.txt** file with only the coefficients.

---

## 🚀 Features
- Parametric CIC filter definition (R, N, differential delay D).
- Automatic FIR compensation filter design, three filter types.
- Group-delay report (CIC + FIR) for delay removal (Bruker GRPDLY style).
- Simulation of the designed filters, including the quantized response.
- Bit-exact fixed-point Python model of the generated hardware.
- Export to Verilog (pipelined or combinational) or to a coefficient .txt (int / hex / bin / float).

---

## 🧮 Filter types

| `filter_type` | Phase | Delay | Start of the filtered signal | Verilog |
|---|---|---|---|---|
| `"linear"` | linear (symmetric FIR) | constant, (taps−1)/2 samples | ramps up during the first (taps−1)/2 samples; remove the delay afterwards (`apply(..., compensate_delay=True)`) | ✅ |
| `"minimum"` | minimum phase (non-linear) | small, frequency dependent | very short transient, but needs phase correction in the spectrum | ✅ |
| `"zero"` | zero (forward + backward, `filtfilt`) | none | starts on the signal curve; only edge effects | ❌ offline only (txt) |

For `"zero"` each pass is designed with the square root of the target magnitude, so the
forward + backward cascade has the desired response. The exported coefficients are those of
**one pass**, to be applied with `scipy.signal.filtfilt(h, 1, x)` (or equivalent).

> The FIR runs at the CIC output rate, `fs_fir = fs / R` (override with `fs_fir=` in the config).

---

## ⚙️ Installation
Clone the repository and install dependencies:

```bash
pip install git+https://github.com/mario-akira/cic_compensator.git
```

---

## ▶️ Usage

```python
from cic_compensator import FilterManager, CICFIRConfig

cfg = CICFIRConfig(
    R=25, N=12,              # CIC decimation and stages
    M=4, taps=72,            # FIR decimation and length
    fs=100e6,                # acquisition (CIC input) rate
    filter_type="linear",    # "linear", "minimum" or "zero"
    coef_bits=16,            # coefficient width
    in_bits=18,              # FIR input width
    out_bits=16,             # FIR output width
)

manager = FilterManager(cfg)
manager.build(f_pass=500e3, gain_db=0)
manager.show_results()               # response (+ quantized response)
manager.stats()                      # taps, delays, word widths
print(manager.delay_info())          # group delays in samples and us

# Exports
manager.export("fir.v", fmt="verilog")                      # decimating FIR in Verilog
manager.export("coeffs.txt", fmt="txt", txt_format="int")   # quantized integers, one per line
manager.export("coeffs.hex", fmt="txt", txt_format="hex")   # two's complement, for $readmemh
manager.export("coeffs_f.txt", fmt="txt", txt_format="float")

# Override widths only for one export
manager.export("fir_12b.v", fmt="verilog", coef_bits=12, in_bits=14, out_bits=14)

# Try another type with the same config
manager.build(500e3, 0, filter_type="minimum")
```

### Fixed point
- Coefficients: signed `coef_bits`, with the largest number of fractional bits that fits
  (`h ≈ H_int / 2**frac_bits`; `frac_bits` can be forced).
- Accumulator: sized for the exact worst case (`acc_bits`).
- Output: full-scale input maps to full-scale output (times the FIR gain).
  `out_shift = frac_bits + in_bits - out_bits`, with rounding and saturation.
  Pass `out_shift=` to trade resolution for headroom.
- `manager.apply_fixed(x_int)` is a bit-exact model of the Verilog output.

### Verilog module
Ports: `clk`, `rst` (synchronous, active high), `x_in[in_bits]`, `valid_in`,
`y_out[out_bits]`, `valid_out`. One output per `M` valid inputs.
With `pipeline=True` (default) the products and a binary adder tree are registered
(latency = ceil(log2(nonzero taps)) + 2 clocks). With `pipeline=False` the sum is combinational (latency 1 clock).

---

## 📂 Project Structure
```
cic_compensator/
├── cic_compensator/         # source folder
│   ├── __init__.py          # init file
│   ├── core.py              # FilterManager / CICFIRConfig
│   ├── designer.py          # filter design (linear, minimum, zero phase)
│   ├── simulator.py         # simulation and plots
│   └── hardware.py          # quantization, Verilog and txt export
├── examples/                # notebook
├── pyproject.toml           # dependencies
└── README.md                # guide file
```
