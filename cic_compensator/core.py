import numpy as np
from scipy import signal

from .designer import design_fir_compensator, normalize_filter_type, group_delay_samples
from .hardware import (FixedPointSpec, fixed_point_filter, generate_verilog,
                       write_coefficients_txt)
from .simulator import simulate_system, plot_response, print_stats


class CICFIRConfig:
    """
    R           : CIC decimation factor
    N           : CIC stages
    M           : FIR decimation factor (polyphase phases)
    taps        : FIR length
    fs          : acquisition (CIC input) sample rate in Hz
    D           : CIC differential delay (default 1)
    filter_type : 'linear', 'minimum' or 'zero'
    coef_bits   : coefficient word width for quantization
    in_bits     : FIR input word width (CIC output, after any truncation)
    out_bits    : FIR output word width
    fs_fir      : FIR sample rate; default fs / R (the CIC output rate)
    """

    def __init__(self, R=10, N=3, M=4, taps=64, fs=100e6, D=1, filter_type="linear",
                 coef_bits=16, in_bits=16, out_bits=16, fs_fir=None):
        self.R, self.N, self.M, self.taps, self.fs = R, N, M, taps, fs
        self.D = D
        self.filter_type = normalize_filter_type(filter_type)
        self.coef_bits, self.in_bits, self.out_bits = coef_bits, in_bits, out_bits
        self.fs_fir = fs / R if fs_fir is None else fs_fir


class FilterManager:
    def __init__(self, config: CICFIRConfig):
        self.cfg = config
        self.fir_coeffs = None
        self.filter_type = config.filter_type
        self.f_pass = None

    # ------------------------------------------------------------------ design
    def _grid(self):
        return np.linspace(0, self.cfg.fs_fir / 2, 2048)

    def build(self, f_pass, gain_db, filter_type=None):
        """Designs the FIR. filter_type overrides the one in the config."""
        if filter_type is not None:
            self.filter_type = normalize_filter_type(filter_type)
        self.f_pass = f_pass
        f = self._grid()
        self.fir_coeffs, self.Hcic, self.h_fir = design_fir_compensator(
            self.cfg, f, f_pass, gain_db, self.filter_type, self.cfg.fs_fir)
        return self.fir_coeffs

    def _check_built(self):
        if self.fir_coeffs is None:
            raise RuntimeError("Call build() first")

    # ------------------------------------------------------------ fixed point
    def fixed_point(self, coef_bits=None, in_bits=None, out_bits=None,
                    frac_bits=None, out_shift=None):
        """Returns the FixedPointSpec (quantized coefficients and word widths)."""
        self._check_built()
        return FixedPointSpec(
            self.fir_coeffs,
            coef_bits or self.cfg.coef_bits,
            in_bits or self.cfg.in_bits,
            out_bits or self.cfg.out_bits,
            frac_bits, out_shift)

    # ----------------------------------------------------------------- export
    def export(self, filename, fmt="verilog", txt_format="int", coef_bits=None,
               in_bits=None, out_bits=None, frac_bits=None, out_shift=None,
               pipeline=True, module_name=None):
        """
        fmt='verilog' : decimating FIR in Verilog (linear or minimum phase only)
        fmt='txt'     : only the coefficients, one per line.
                        txt_format: 'int' (quantized), 'hex', 'bin' or 'float'
        """
        self._check_built()
        fmt = fmt.lower()
        if fmt in ("txt", "text", "coeffs"):
            return self.export_coefficients(filename, txt_format, coef_bits, frac_bits)
        if fmt in ("v", "verilog"):
            return self.export_hardware(filename, coef_bits, in_bits, out_bits,
                                        frac_bits, out_shift, pipeline, module_name)
        raise ValueError("fmt must be 'verilog' or 'txt'")

    def export_coefficients(self, filename="fir_coeffs.txt", txt_format="int",
                            coef_bits=None, frac_bits=None):
        self._check_built()
        cb = coef_bits or self.cfg.coef_bits
        fb = write_coefficients_txt(self.fir_coeffs, filename, txt_format, cb, frac_bits)
        msg = f"Coefficients written: {filename} ({txt_format}"
        msg += f", {cb} bits, value = int / 2^{fb})" if fb is not None else ")"
        print(msg)
        if self.filter_type == "zero":
            print("Note: zero-phase coefficients must be applied forward AND backward (filtfilt).")
        return fb

    def export_hardware(self, filename="fir_decim.v", coef_bits=None, in_bits=None,
                        out_bits=None, frac_bits=None, out_shift=None, pipeline=True,
                        module_name=None):
        self._check_built()
        if self.filter_type == "zero":
            raise ValueError(
                "Zero-phase filtering is non-causal (forward + backward pass over the whole "
                "record) and cannot be a streaming Verilog FIR. Export the coefficients with "
                "fmt='txt' and apply them offline, or use 'linear' / 'minimum' for hardware.")
        spec = self.fixed_point(coef_bits, in_bits, out_bits, frac_bits, out_shift)
        if spec.peak_sine_output_fs > 1.01:
            print(f"Warning: a full-scale sine at the FIR gain peak gives "
                  f"{spec.peak_sine_output_fs:.2f}x output full scale and will saturate "
                  "(lower gain_db, add out_bits headroom via out_shift, or scale the input).")
        if module_name is None:
            module_name = f"fir_decim_{self.filter_type}"
        d = self.delay_info()
        header = (f"filter_type={self.filter_type}  taps={self.cfg.taps}  M={self.cfg.M}\n"
                  f"CIC: R={self.cfg.R} N={self.cfg.N} D={self.cfg.D} fs={self.cfg.fs:g} Hz\n"
                  f"FIR fs={self.cfg.fs_fir:g} Hz  f_pass={self.f_pass:g} Hz\n"
                  f"FIR group delay: {d['fir_delay_samples_in']} input samples")
        latency = generate_verilog(spec, self.cfg.M, filename, module_name, pipeline, header)
        self.last_spec = spec
        return spec, latency

    # ---------------------------------------------------------------- delays
    def delay_info(self):
        """Group delays of CIC and FIR (useful for Bruker-style GRPDLY removal)."""
        self._check_built()
        fs_fir = self.cfg.fs_fir
        d_fir = group_delay_samples(self.fir_coeffs, self.filter_type)
        d_cic = self.cfg.N * (self.cfg.R * self.cfg.D - 1) / 2 / self.cfg.R
        return {
            "filter_type": self.filter_type,
            "fir_delay_samples_in": round(float(d_fir), 4),
            "fir_delay_samples_out": round(float(d_fir) / self.cfg.M, 4),
            "fir_delay_us": round(float(d_fir) / fs_fir * 1e6, 4),
            "cic_delay_samples_fir_rate": round(d_cic, 4),
            "cic_delay_us": round(d_cic / fs_fir * 1e6, 4),
            "total_delay_us": round((float(d_fir) + d_cic) / fs_fir * 1e6, 4),
        }

    # -------------------------------------------------------------- filtering
    def apply(self, x, compensate_delay=True):
        """
        Floating-point filtering + decimation by M of a signal at the FIR input rate.
          linear : causal FIR; with compensate_delay the (taps-1)/2 delay is removed
                   (integer part by shifting, fractional half sample by a phase ramp),
                   exactly as done with Bruker's GRPDLY.
          minimum: causal FIR, no correction.
          zero   : filtfilt (offline, zero phase).
        Returns y at fs_fir / M.
        """
        self._check_built()
        h = self.fir_coeffs
        x = np.asarray(x)
        if self.filter_type == "zero":
            y = signal.filtfilt(h, [1.0], x)
        elif self.filter_type == "linear" and compensate_delay:
            d = (len(h) - 1) / 2
            di = int(np.floor(d))
            y = signal.lfilter(h, [1.0], np.concatenate([x, np.zeros(di + 1, dtype=x.dtype)]))
            y = y[di:di + len(x) + 1]
            if d - di:
                y = _frac_advance(y, d - di)
            y = y[:len(x)]
        else:
            y = signal.lfilter(h, [1.0], x)
        return y[::self.cfg.M]

    def apply_fixed(self, x_int, **fixed_kwargs):
        """Bit-exact model of the Verilog (no delay compensation)."""
        if self.filter_type == "zero":
            raise ValueError("No fixed-point hardware model for zero-phase filtering")
        spec = self.fixed_point(**fixed_kwargs)
        return fixed_point_filter(x_int, spec, self.cfg.M)

    # ------------------------------------------------------------------ plots
    def show_results(self, f_pass=None, quantized=True):
        self._check_built()
        f_pass = f_pass or self.f_pass
        f = self._grid()
        w, h, H_total = simulate_system(f, self.fir_coeffs, self.Hcic, self.cfg.fs_fir,
                                        self.filter_type)
        h_q = None
        if quantized:
            spec = self.fixed_point()
            _, hq = signal.freqz(spec.h_quantized, worN=f, fs=self.cfg.fs_fir)
            h_q = np.abs(hq) ** 2 if self.filter_type == "zero" else hq
        plot_response(f, self.Hcic, h, H_total, f_pass, self.filter_type, h_q)

    def stats(self):
        self._check_built()
        fixed = self.fixed_point().summary() if self.filter_type != "zero" else \
            {"coef_bits": self.cfg.coef_bits}
        print_stats(self.fir_coeffs, filter_type=self.filter_type,
                    delay=self.delay_info(), fixed=fixed)


def _frac_advance(y, frac):
    """Advances y by a fractional number of samples (linear phase in frequency)."""
    n = len(y)
    nfft = int(2 ** np.ceil(np.log2(2 * n)))
    Y = np.fft.fft(y, nfft)
    k = np.fft.fftfreq(nfft)
    out = np.fft.ifft(Y * np.exp(2j * np.pi * k * frac))[:n]
    return out if np.iscomplexobj(y) else out.real
