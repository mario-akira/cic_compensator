import numpy as np
from scipy import signal

FILTER_TYPES = ("linear", "minimum", "zero")

_ALIASES = {
    "linear": "linear", "linear_phase": "linear", "lin": "linear",
    "minimum": "minimum", "minimum_phase": "minimum", "min": "minimum",
    "zero": "zero", "zero_phase": "zero", "filtfilt": "zero",
}


def normalize_filter_type(filter_type):
    """Accepts 'linear', 'minimum' or 'zero' (and a few aliases)."""
    key = str(filter_type).lower().replace("-", "_").replace(" ", "_")
    if key not in _ALIASES:
        raise ValueError(
            f"Unknown filter_type '{filter_type}'. Use one of: {', '.join(FILTER_TYPES)}"
        )
    return _ALIASES[key]


def cic_response(f, R, N, fs, D=1):
    """
    Normalized magnitude response of a CIC decimator.

    f  : frequencies in Hz
    R  : CIC decimation factor
    N  : number of stages
    fs : CIC INPUT sample rate (Hz)
    D  : differential delay (usually 1)
    """
    f_norm = np.asarray(f, dtype=float) / fs
    H = np.abs(R * D * np.sinc(f_norm * R * D) / np.sinc(f_norm)) ** N
    return H / np.max(H)


def _desired_response(Hcic, f, f_pass, power=1.0):
    H_desired = np.zeros_like(f)
    mask = f <= f_pass
    H_desired[mask] = (1.0 / Hcic[mask]) ** power
    return H_desired


def design_fir_compensator(cfg, f, f_pass, gain_db, filter_type="linear", fs_fir=None):
    """
    Designs the FIR that compensates the CIC droop.

    filter_type:
      'linear'  - symmetric FIR, constant group delay of (taps-1)/2 samples.
                  Hardware friendly; remove the delay afterwards (Bruker GRPDLY style).
      'minimum' - minimum-phase FIR with the same magnitude response. Small delay,
                  short start-up transient, but non-linear phase. Hardware friendly.
      'zero'    - coefficients meant to be applied forward and backward (filtfilt).
                  Each pass is designed with sqrt of the target magnitude so the
                  combined response matches. Zero delay/phase, OFFLINE ONLY.

    f      : frequency grid in Hz, from 0 to fs_fir/2
    fs_fir : sample rate seen by the FIR (CIC output rate). Defaults to cfg.fs / cfg.R.

    Returns (fir, Hcic, h) where h is the complex response of ONE pass of the FIR
    evaluated on f.
    """
    filter_type = normalize_filter_type(filter_type)
    if fs_fir is None:
        fs_fir = cfg.fs / cfg.R

    D = getattr(cfg, "D", 1)
    Hcic = cic_response(f, cfg.R, cfg.N, cfg.fs, D)
    gain_target = 10 ** (gain_db / 20)

    if filter_type == "zero":
        H_desired = _desired_response(Hcic, f, f_pass, power=0.5)
        gain_pass = np.sqrt(gain_target)
    else:
        H_desired = _desired_response(Hcic, f, f_pass, power=1.0)
        gain_pass = gain_target

    fir = signal.firwin2(cfg.taps, f, H_desired, fs=fs_fir)

    if filter_type == "minimum":
        # Same magnitude as the linear-phase design, minimum-phase response.
        fir = signal.minimum_phase(fir, method="homomorphic",
                                   n_fft=2 ** int(np.ceil(np.log2(64 * cfg.taps))),
                                   half=False)

    _, h = signal.freqz(fir, worN=f, fs=fs_fir)
    fir = fir * (gain_pass / np.max(np.abs(h)))
    _, h = signal.freqz(fir, worN=f, fs=fs_fir)

    return fir, Hcic, h


def effective_response(h, filter_type):
    """Response actually seen by the signal (zero-phase applies the FIR twice)."""
    if normalize_filter_type(filter_type) == "zero":
        return np.abs(h) ** 2
    return h


def group_delay_samples(fir, filter_type, f=None, fs=1.0):
    """
    Group delay in FIR input samples.
    linear  -> exact constant (taps-1)/2
    zero    -> 0
    minimum -> group delay at DC (it varies with frequency); pass f/fs to get the curve.
    """
    filter_type = normalize_filter_type(filter_type)
    if filter_type == "linear":
        return (len(fir) - 1) / 2
    if filter_type == "zero":
        return 0.0
    if f is None:
        _, gd = signal.group_delay((fir, [1.0]), w=[0.0])
        return float(gd[0])
    _, gd = signal.group_delay((fir, [1.0]), w=f, fs=fs)
    return gd
