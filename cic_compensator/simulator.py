import matplotlib.pyplot as plt
import numpy as np
from scipy import signal

from .designer import effective_response, normalize_filter_type

_TYPE_LABEL = {"linear": "linear phase", "minimum": "minimum phase", "zero": "zero phase (filtfilt)"}


def simulate_system(f, fir, Hcic, fs, filter_type="linear"):
    """
    Simulates the CIC+FIR magnitude response.
    fs is the FIR sample rate. For 'zero' the FIR is applied twice (|h|^2).
    """
    w, h = signal.freqz(fir, worN=f, fs=fs)
    h_eff = effective_response(h, filter_type)
    H_total = np.abs(Hcic * np.abs(h_eff))
    return w, h_eff, H_total


def plot_response(f, Hcic, h, H_total, f_pass, filter_type="linear", h_quant=None):
    """Plots CIC, FIR and the cascade (optionally also the quantized FIR)."""
    eps = 1e-12
    label = _TYPE_LABEL[normalize_filter_type(filter_type)]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 8))
    for ax in (ax1, ax2):
        ax.plot(f, 20 * np.log10(np.abs(Hcic) + eps), label="CIC")
        ax.plot(f, 20 * np.log10(np.abs(h) + eps), label=f"FIR ({label})")
        ax.plot(f, 20 * np.log10(H_total + eps), label="CIC+FIR")
        if h_quant is not None:
            ax.plot(f, 20 * np.log10(np.abs(Hcic) * np.abs(h_quant) + eps), "--",
                    label="CIC+FIR (quantized)")
        ax.axvline(f_pass, linestyle="--", color="gray", label="f_pass")
        ax.set_xlabel("Frequency (Hz)")
        ax.set_ylabel("dB")
        ax.grid(True)
    ax1.set_title("System Response")
    ax1.legend()
    mask = f <= 1.2 * f_pass
    ax2.set_xlim(0, 1.2 * f_pass)
    ymin = np.min(20 * np.log10(H_total[mask] + eps))
    ax2.set_ylim(max(ymin - 1, -20), None)
    ax2.set_title("Passband detail")
    plt.tight_layout()
    plt.show()


def print_stats(fir, sh_fir=None, filter_type="linear", delay=None, fixed=None):
    """Shows data from the filter design."""
    print("-" * 40)
    print("Filter Stats")
    print("-" * 40)
    print(f"Filter type: {_TYPE_LABEL[normalize_filter_type(filter_type)]}")
    print(f"Number of Taps: {len(fir)}")
    if sh_fir is not None:
        print(f"Shift suggestion: {sh_fir}")
    dc = np.sum(fir)
    if normalize_filter_type(filter_type) == "zero":
        dc = dc ** 2
    print(f"DC Gain (FIR): {20 * np.log10(abs(dc)):.2f} dB")
    if delay:
        for k, v in delay.items():
            print(f"{k}: {v}")
    if fixed:
        for k, v in fixed.items():
            print(f"{k}: {v}")
    print("-" * 40)
