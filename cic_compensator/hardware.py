import numpy as np


# ---------------------------------------------------------------------------
# Quantization
# ---------------------------------------------------------------------------

def polyphase_decompose(h, M):
    """Splits h into its M polyphase branches (kept for compatibility)."""
    return [np.asarray(h)[k::M] for k in range(M)]


def choose_frac_bits(h, coef_bits):
    """Largest number of fractional bits so every coefficient fits in coef_bits (signed)."""
    h = np.asarray(h, dtype=float)
    max_abs = np.max(np.abs(h))
    if max_abs == 0:
        return coef_bits - 1
    frac = coef_bits - 1 - int(np.floor(np.log2(max_abs)))
    lim = 2 ** (coef_bits - 1) - 1
    while np.max(np.abs(np.round(h * 2.0 ** frac))) > lim:
        frac -= 1
    return frac


def quantize_coeffs(h, coef_bits=16, frac_bits=None):
    """
    Quantizes the coefficients to signed integers of coef_bits bits.
    Returns (h_int, frac_bits): h ~= h_int / 2**frac_bits.
    """
    if frac_bits is None:
        frac_bits = choose_frac_bits(h, coef_bits)
    h_int = np.round(np.asarray(h, dtype=float) * 2.0 ** frac_bits).astype(np.int64)
    lim = 2 ** (coef_bits - 1)
    if np.any(h_int > lim - 1) or np.any(h_int < -lim):
        raise ValueError(f"Coefficients do not fit in {coef_bits} bits with frac_bits={frac_bits}")
    return h_int, frac_bits


def quantize(phases, bits=16):
    """Legacy helper: quantizes a list of arrays with a common scale."""
    allc = np.concatenate([np.asarray(p, dtype=float) for p in phases])
    _, frac = quantize_coeffs(allc, bits)
    return [np.round(np.asarray(p) * 2.0 ** frac).astype(np.int64) for p in phases]


class FixedPointSpec:
    """
    Everything the hardware needs to know about word widths.

    Output scaling: full-scale input (+-1 in Q(in_bits-1)) maps to full-scale output
    (+-1 in Q(out_bits-1)) times the FIR gain. So out_shift = frac_bits + in_bits - out_bits
    unless given explicitly. Extra output bits therefore add resolution, not headroom;
    if the FIR gain is above 1 (gain_db > 0) the output can saturate, which is reported
    by `peak_output_fs`.
    """

    def __init__(self, h, coef_bits=16, in_bits=16, out_bits=16, frac_bits=None, out_shift=None):
        self.coef_bits, self.in_bits, self.out_bits = int(coef_bits), int(in_bits), int(out_bits)
        self.h_int, self.frac_bits = quantize_coeffs(h, coef_bits, frac_bits)
        self.taps = len(self.h_int)

        # exact worst-case accumulator magnitude
        max_in = 2 ** (self.in_bits - 1)
        worst = int(np.sum(np.abs(self.h_int))) * max_in
        self.acc_bits = max(int(worst).bit_length() + 1, self.in_bits + self.coef_bits)

        self.out_shift = (self.frac_bits + self.in_bits - self.out_bits
                          if out_shift is None else int(out_shift))
        # output relative to output full scale (>1 means it may saturate)
        scale = 2 ** (self.in_bits - 1) / 2.0 ** self.out_shift / 2 ** (self.out_bits - 1)
        # full-scale sinusoid at the frequency of maximum FIR gain
        H = np.abs(np.fft.rfft(self.h_int, 1 << 14))
        self.peak_sine_output_fs = float(np.max(H)) * scale
        # pathological worst case (input = +-full scale matching coefficient signs)
        self.peak_output_fs = worst / 2.0 ** self.out_shift / 2 ** (self.out_bits - 1)

    @property
    def h_quantized(self):
        return self.h_int / 2.0 ** self.frac_bits

    def summary(self):
        return {
            "taps": self.taps,
            "coef_bits": self.coef_bits,
            "frac_bits": self.frac_bits,
            "in_bits": self.in_bits,
            "out_bits": self.out_bits,
            "acc_bits": self.acc_bits,
            "out_shift": self.out_shift,
            "fs_sine_output_fs": round(self.peak_sine_output_fs, 4),
            "worst_case_output_fs": round(self.peak_output_fs, 4),
        }


def _round_shift_sat(acc, shift, out_bits):
    acc = np.asarray(acc, dtype=object)
    if shift > 0:
        y = (acc + (1 << (shift - 1))) >> shift   # round half up (same as Verilog)
    else:
        y = acc << (-shift)
    hi, lo = 2 ** (out_bits - 1) - 1, -(2 ** (out_bits - 1))
    return np.array([min(max(int(v), lo), hi) for v in y], dtype=np.int64)


def fixed_point_filter(x_int, spec: FixedPointSpec, M=1):
    """
    Bit-exact model of the generated Verilog (causal FIR + decimation by M).
    x_int: integer input samples. Output sample k is produced after input sample
    k*M + (M-1) (the same samples the hardware outputs).
    """
    x = np.asarray(x_int, dtype=np.int64)
    lim = 2 ** (spec.in_bits - 1)
    if np.any(x >= lim) or np.any(x < -lim):
        raise ValueError(f"Input does not fit in {spec.in_bits} bits")
    acc = np.convolve(x.astype(object), spec.h_int.astype(object))[: len(x)]
    acc = acc[M - 1::M]
    return _round_shift_sat(acc, spec.out_shift, spec.out_bits)


# ---------------------------------------------------------------------------
# Text export
# ---------------------------------------------------------------------------

def write_coefficients_txt(h, filename="fir_coeffs.txt", fmt="int", coef_bits=16, frac_bits=None):
    """
    Writes ONLY the coefficients, one per line.
      fmt='float' : floating point values (full precision)
      fmt='int'   : signed integers quantized to coef_bits
      fmt='hex'   : two's complement hex of coef_bits (ready for $readmemh)
      fmt='bin'   : two's complement binary of coef_bits (ready for $readmemb)
    Returns frac_bits used (None for float).
    """
    fmt = fmt.lower()
    with open(filename, "w") as fh:
        if fmt == "float":
            for c in h:
                fh.write(f"{float(c):.18e}\n")
            return None
        h_int, frac_bits = quantize_coeffs(h, coef_bits, frac_bits)
        mask = (1 << coef_bits) - 1
        for c in h_int:
            c = int(c)
            if fmt == "int":
                fh.write(f"{c}\n")
            elif fmt == "hex":
                fh.write(f"{c & mask:0{(coef_bits + 3) // 4}X}\n")
            elif fmt == "bin":
                fh.write(f"{c & mask:0{coef_bits}b}\n")
            else:
                raise ValueError("fmt must be 'float', 'int', 'hex' or 'bin'")
    return frac_bits


# ---------------------------------------------------------------------------
# Verilog export
# ---------------------------------------------------------------------------

def _vconst(value, width):
    value = int(value)
    return f"-{width}'sd{-value}" if value < 0 else f"{width}'sd{value}"


def generate_verilog(spec, M=1, filename="fir_decim.v", module_name="fir_decim",
                     pipeline=True, header=None):
    """
    Generates a decimating FIR (decimation M) in Verilog-2001.

    Ports: clk, rst (synchronous, active high), x_in[in_bits], valid_in,
           y_out[out_bits], valid_out (1 clock pulse per output sample).

    One output is computed every M valid input samples; only those outputs are
    calculated (same work as a polyphase decimator). With pipeline=True the products
    are registered and summed in a registered binary adder tree, so the design closes
    timing at high clock rates; latency = ceil(log2(nonzero_taps)) + 2 clocks.
    With pipeline=False the sum is combinational (latency 1 clock).

    Backwards compatibility: if `spec` is a list of polyphase phases (old API) it is
    rebuilt into a FixedPointSpec with 16-bit words.
    """
    if isinstance(spec, (list, tuple)):
        h = np.zeros(sum(len(p) for p in spec))
        for k, p in enumerate(spec):
            h[k::len(spec)] = np.asarray(p, dtype=float) / 2 ** 15
        spec = FixedPointSpec(h, 16, 16, 16)

    IW, OW, CW, AW = spec.in_bits, spec.out_bits, spec.coef_bits, spec.acc_bits
    L = spec.taps
    S = spec.out_shift
    nz = [i for i in range(L) if spec.h_int[i] != 0]
    if not nz:
        raise ValueError("All coefficients quantized to zero; increase coef_bits")
    PW = max(1, int(np.ceil(np.log2(M)))) if M > 1 else 1

    lines = []
    w = lines.append
    w("// Auto-generated by cic_compensator - do not edit by hand")
    if header:
        for hl in str(header).splitlines():
            w(f"// {hl}")
    for k, v in spec.summary().items():
        w(f"// {k:22s}: {v}")
    w(f"// decimation M          : {M}")
    w(f"// pipeline              : {pipeline}")
    w("`timescale 1ns / 1ps")
    w(f"module {module_name} (")
    w("    input  wire                 clk,")
    w("    input  wire                 rst,")
    w(f"    input  wire signed [{IW-1}:0]  x_in,")
    w("    input  wire                 valid_in,")
    w(f"    output reg  signed [{OW-1}:0]  y_out,")
    w("    output reg                  valid_out")
    w(");")
    w("")
    w(f"localparam integer IW = {IW};")
    w(f"localparam integer CW = {CW};")
    w(f"localparam integer AW = {AW};")
    w(f"localparam integer OW = {OW};")
    w("")
    w("// Coefficients (h[i] = H_i / 2^%d)" % spec.frac_bits)
    for i in range(L):
        w(f"localparam signed [CW-1:0] H{i} = {_vconst(spec.h_int[i], CW)};")
    w("")

    # delay line: x_d0 is the previous input, window = {x_in, x_d0 .. x_d(L-2)}
    for i in range(L - 1):
        w(f"reg signed [IW-1:0] x_d{i};")
    w("")
    if M > 1:
        w(f"reg [{PW-1}:0] phase;")
        w(f"wire fire = valid_in && (phase == {M-1});")
    else:
        w("wire fire = valid_in;")
    w("")
    w("always @(posedge clk) begin")
    w("    if (rst) begin")
    if M > 1:
        w("        phase <= 0;")
    for i in range(L - 1):
        w(f"        x_d{i} <= 0;")
    w("    end else if (valid_in) begin")
    if M > 1:
        w(f"        phase <= (phase == {M-1}) ? 0 : phase + 1'b1;")
    for i in range(L - 1):
        w(f"        x_d{i} <= " + ("x_in;" if i == 0 else f"x_d{i-1};"))
    w("    end")
    w("end")
    w("")

    def tap_expr(i):
        src = "x_in" if i == 0 else f"x_d{i-1}"
        return f"$signed({src}) * H{i}"

    if pipeline:
        # stage 0: registered products
        w("// Stage 0: products")
        for j, i in enumerate(nz):
            w(f"reg signed [AW-1:0] s0_{j};")
        w("reg v0;")
        w("always @(posedge clk) begin")
        w("    if (rst) v0 <= 1'b0; else v0 <= fire;")
        w("    if (fire) begin")
        for j, i in enumerate(nz):
            w(f"        s0_{j} <= {tap_expr(i)};")
        w("    end")
        w("end")
        w("")
        level, n = 0, len(nz)
        while n > 1:
            nxt = (n + 1) // 2
            w(f"// Adder tree level {level+1}")
            for j in range(nxt):
                w(f"reg signed [AW-1:0] s{level+1}_{j};")
            w(f"reg v{level+1};")
            w("always @(posedge clk) begin")
            w(f"    if (rst) v{level+1} <= 1'b0; else v{level+1} <= v{level};")
            for j in range(nxt):
                a, b = 2 * j, 2 * j + 1
                if b < n:
                    w(f"    s{level+1}_{j} <= s{level}_{a} + s{level}_{b};")
                else:
                    w(f"    s{level+1}_{j} <= s{level}_{a};")
            w("end")
            w("")
            level, n = level + 1, nxt
        acc_name, v_name = f"s{level}_0", f"v{level}"
    else:
        w("// Combinational multiply-accumulate")
        w("reg signed [AW-1:0] acc_c;")
        w("always @(*) begin")
        w("    acc_c = 0;")
        for i in nz:
            w(f"    acc_c = acc_c + {tap_expr(i)};")
        w("end")
        w("")
        acc_name, v_name = "acc_c", "fire"

    # rounding, shift and saturation
    w("// Rounding, scaling and saturation")
    RW = AW + 1 + max(0, -S)
    w(f"localparam integer RW = {RW};")
    w(f"wire signed [RW-1:0] acc_ext = {acc_name};")
    if S > 0:
        w(f"localparam signed [RW-1:0] RND = {_vconst(1 << (S - 1), RW)};")
        w("wire signed [RW-1:0] acc_rnd = acc_ext + RND;")
        w(f"wire signed [RW-1:0] acc_sh  = acc_rnd >>> {S};")
    elif S == 0:
        w("wire signed [RW-1:0] acc_sh  = acc_ext;")
    else:
        w(f"wire signed [RW-1:0] acc_sh  = acc_ext <<< {-S};")
    maxv = 2 ** (OW - 1) - 1
    w(f"localparam signed [RW-1:0] YMAX = {_vconst(maxv, RW)};")
    w(f"localparam signed [RW-1:0] YMIN = {_vconst(-maxv - 1, RW)};")
    w("")
    w("always @(posedge clk) begin")
    w("    if (rst) begin")
    w("        y_out     <= 0;")
    w("        valid_out <= 1'b0;")
    w("    end else begin")
    w(f"        valid_out <= {v_name};")
    w(f"        if ({v_name}) begin")
    w("            if (acc_sh > YMAX)      y_out <= YMAX[OW-1:0];")
    w("            else if (acc_sh < YMIN) y_out <= YMIN[OW-1:0];")
    w("            else                    y_out <= acc_sh[OW-1:0];")
    w("        end")
    w("    end")
    w("end")
    w("")
    w("endmodule")

    with open(filename, "w") as fh:
        fh.write("\n".join(lines) + "\n")

    latency = (int(np.ceil(np.log2(len(nz)))) + 2) if pipeline else 1
    print(f"Verilog generated: {filename} (latency {latency} clk after the deciding input)")
    return latency
