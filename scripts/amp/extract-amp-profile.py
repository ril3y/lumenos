#!/usr/bin/env python3
"""Per-capture TAS5806 amp DSP-table extractor (host-side, offline, fail-closed).

Reads a SAVED stock `boot_a` snapshot (from the lemonshatter backup), recovers the
vendor kernel's kallsyms, PROVES the amp role/replay-bound from the ACTUAL consumer
code (`tas5806_init_dsp_work`), and emits two role-named payloads + a manifest — or,
on any unmet gate, emits NOTHING but an `audio-unavailable.json` so mandatory
provisioning can continue.

It gates the *platform / consumer / grammar contract* from a reviewed board profile,
NOT the per-unit coefficient bytes (those legitimately vary). Payload hashes identify
what was recovered; they are not an input gate.

Role binding, calls and productive replay loops are proven by a bounded semantic
AArch64 decoder. Function and payload hashes record provenance only. Unknown
instruction sets, layouts, kallsyms address modes or ambiguous extents fail closed.

Never opens a device, USB, eMMC/env; never executes the kernel/image. Input is an
immutable regular file. Contract: agent-mail/boot-diagnostic-20261205/amp-review/
host-extractor-contract.txt (codex).

Usage:
  extract-amp-profile.py --boot-a SNAP --profile P.json --out-dir DIR [--capture-id ID]
  extract-amp-profile.py --self-test
"""
import argparse, ast, hashlib, importlib.util, json, os, re, stat, struct, sys, tempfile, time
from pathlib import Path

TOOL_VERSION = "0.4.0"
HERE = Path(__file__).resolve().parent
TAIL_SERVICES = ("sprintf", "request_threaded_irq", "gpiod_get_value", "queue_delayed_work_on", "_dev_err", "__stack_chk_fail")
TAIL_GLOBALS = ("__stack_chk_guard", "system_wq")
VENDOR = HERE / "vendor" / "vmlinux_to_elf_kallsyms.py"
# Explicit sibling path works under python -I and never searches cwd/PYTHONPATH.
_decoder_spec = importlib.util.spec_from_file_location("_amp_consumer_decoder", HERE / "aarch64_dsp_consumer.py")
_decoder = importlib.util.module_from_spec(_decoder_spec)
_decoder_spec.loader.exec_module(_decoder)
decode_consumer, DecodeError = _decoder.prove, _decoder.DecodeError


class Unsupported(Exception):
    """Any unmet precondition. Caught at top level -> fail closed, emit no payloads."""


class SymbolMap(dict):
    """Named symbols plus every observed VA, including duplicate-name entries."""


class Usage(Exception):
    """Caller contract violation (e.g. a non-fresh out-dir). Does NOT write a marker
    into a destination that may already hold a generation."""


def die(reason):
    raise Unsupported(reason)


# =============================================================== source / header
MAX_SOURCE_BYTES = 256 << 20  # a stock boot_a capture is ~64 MiB; cap buffering

def read_immutable(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            die(f"source {path} is not a regular file")
        if st.st_size > MAX_SOURCE_BYTES:
            die(f"source {path} is {st.st_size} bytes > cap {MAX_SOURCE_BYTES}")
        data = b""
        while len(data) <= MAX_SOURCE_BYTES:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            data += chunk
        return data
    finally:
        os.close(fd)


def parse_android(boot, prof):
    if len(boot) < 48:
        die(f"source too small to hold an Android boot header ({len(boot)} bytes)")
    if boot[:8] != b"ANDROID!":
        die("not an Android boot image (missing ANDROID! magic)")
    (ksize, _ka, rsize, _ra, _ss, _sa, _tags, page, hdrver, _os) = struct.unpack_from("<10I", boot, 8)
    src = prof["source"]["android_header"]
    if hdrver not in src["accept_header_versions"]:
        die(f"android header version {hdrver} not accepted by profile")
    if not (src["min_page_size"] <= page <= src["max_page_size"]) or (page & (page - 1)):
        die(f"implausible page_size {page}")
    koff = page
    if ksize <= 0 or koff + ksize > len(boot):
        die(f"kernel bounds out of file (off={koff} size={ksize} file={len(boot)})")
    return {"header_version": hdrver, "page_size": page, "kernel_offset": koff,
            "kernel_size": ksize, "ramdisk_size": rsize}


def verify_image(kernel, prof):
    ki = prof["source"]["kernel_image"]
    if len(kernel) < 64:
        die("kernel too small to hold an AArch64 Image header")
    if kernel[:2] == b"\x1f\x8b" or kernel[:4] == b"\x04\x22\x4d\x18":
        die("kernel appears compressed; this profile expects a raw AArch64 Image")
    if ki.get("require_image_magic") and kernel[56:60] != b"ARM\x64":
        die("decompressed kernel lacks AArch64 Image magic 'ARM\\x64' at 0x38")
    # honour the declared endianness instead of merely asserting it: AArch64 Image
    # header flags live at 0x18 (little-endian u64); bit 0 == 1 means a big-endian kernel.
    if ki.get("little_endian"):
        if struct.unpack_from("<Q", kernel, 0x18)[0] & 1:
            die("Image header flags mark a big-endian kernel; profile declares little-endian")


# =============================================================== kallsyms
def load_vendor_finder(kernel):
    src = VENDOR.read_text()
    tree = ast.parse(src)
    tree.body = [n for n in tree.body if not (
        isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("vmlinux_to_elf."))]
    from types import SimpleNamespace
    ns = {"ArchitectureName": SimpleNamespace(aarch64="aarch64"), "__name__": "offline_kallsyms"}
    exec(compile(tree, str(VENDOR), "exec"), ns)
    Finder = ns["KallsymsFinder"]
    Finder.preprocess_uimage_header = lambda self: None
    Finder.preprocess_elf_rela_table = lambda self: setattr(self, "is_relocated", False)
    Finder.extract_db_information = lambda self: None

    def known_arch(self):
        self.is_64_bits = True
        self.is_big_endian = False
        self.elf_machine = 183
        self.architecture = "aarch64"
    Finder.guess_architecture = known_arch
    try:
        return Finder(kernel, bit_size=64)
    except Exception as e:
        die(f"kallsyms discovery failed: {e!r}")


def recover_symbols(kernel, prof):
    f = load_vendor_finder(kernel)
    ks = prof["kallsyms"]
    need = ["num_symbols", "has_base_relative", "has_absolute_percpu",
            "relative_base_address", "kallsyms_addresses_or_offsets__offset",
            "kallsyms_num_syms__offset", "kallsyms_names__offset",
            "kallsyms_markers__offset", "kallsyms_token_table__offset",
            "kallsyms_token_index__offset"]
    meta = {}
    for k in need:
        if not hasattr(f, k):
            die(f"parser missing attribute {k}")
        meta[k] = getattr(f, k)
    count = meta["num_symbols"]
    if not (ks["min_symbols"] <= count <= ks["max_symbols"]):
        die(f"implausible symbol count {count}")
    if not meta["has_base_relative"]:
        die("kallsyms is not base-relative (profile requires it)")
    if meta["has_absolute_percpu"]:
        die("kallsyms absolute-percpu flag mismatch vs profile")

    base = meta["relative_base_address"]
    from collections import Counter
    try:
        tok_index = struct.unpack_from("<256H", kernel, meta["kallsyms_token_index__offset"])
        tokens = []
        for off in tok_index:
            p = meta["kallsyms_token_table__offset"] + off
            tokens.append(kernel[p:kernel.index(b"\0", p)])
        if len(tokens) != 256:
            die("token table != 256 entries")
        names_start = meta["kallsyms_names__offset"]
        pos = names_start
        addr_off = meta["kallsyms_addresses_or_offsets__offset"]
        symbols, seq, name_counts, markers_ok, maxname = SymbolMap(), [], Counter(), 0, 0
        for i in range(count):
            if i % 256 == 0:
                mk = struct.unpack_from("<I", kernel, meta["kallsyms_markers__offset"] + 4 * (i // 256))[0]
                if mk != pos - names_start:
                    die(f"name marker mismatch at symbol {i}")
                markers_ok += 1
            n = kernel[pos]; pos += 1
            maxname = max(maxname, n)
            nm = b"".join(tokens[x] for x in kernel[pos:pos + n]).decode("ascii", "replace")[1:]
            pos += n
            addr = base + struct.unpack_from("<I", kernel, addr_off + 4 * i)[0]
            symbols[nm] = addr
            seq.append((nm, addr))
            name_counts[nm] += 1
    except Unsupported:
        raise
    except Exception as e:
        die(f"independent kallsyms decode failed: {e!r}")

    symbols.all_addresses = frozenset(a for _, a in seq)

    # independent cross-check: our full decoded sequence must equal the parser's
    fsyms = getattr(f, "symbols", None)
    if fsyms is None or len(fsyms) != count:
        die("parser symbol list missing or length mismatch")
    for i, s in enumerate(fsyms):
        if (s.name, s.virtual_address) != seq[i]:
            die(f"decoded sequence diverges from parser at index {i}")

    # requested symbols must each occur EXACTLY once (no ambiguous/duplicate evidence)
    requested = {prof["symbols"]["consumer"], *prof["symbols"]["roles"].values(),
                 *prof["consumer_cfg"]["call_symbols"]}
    requested.update(n for n in (*TAIL_SERVICES, *TAIL_GLOBALS) if n in symbols)
    for nm in requested:
        if name_counts.get(nm, 0) != 1:
            die(f"requested symbol {nm} occurs {name_counts.get(nm,0)}x (need exactly 1)")

    anc = ks["anchors"]
    if symbols.get(anc["text_symbol_equals_base"]) != base:
        die("_text != recovered base; base resolution unproven")
    banner = symbols.get(anc["banner_symbol"])
    if banner is None or not 0 <= banner - base < len(kernel) or not re.match(rb"Linux version [0-9]+\.[0-9]+(?:\.[0-9]+)?[ -]", kernel[banner - base:banner - base + 128]):
        die("linux_banner anchor/prefix mismatch")

    # relocation-grounded base proof (defeats a biased relative_base_address): the slot
    # just before num_syms must carry an R_AARCH64_RELATIVE whose addend == base.
    rstart = getattr(f, "elf64_rela_start", None)
    rend = getattr(f, "elf64_rela_end_excl", None)
    if rstart is None or rend is None or rend <= rstart or rend > len(kernel):
        die("cannot locate relocation table to ground the kernel base")
    base_slot = meta["kallsyms_num_syms__offset"] - 8
    if struct.unpack_from("<Q", kernel, base_slot)[0] != 0:
        die("base slot is not zero pre-relocation; unexpected base-storage mode")
    reloc_ok = False
    for p in range(rstart, rend - 23, 24):
        off, info, addend = struct.unpack_from("<QQQ", kernel, p)
        if off == base + base_slot:
            if (info & 0xffffffff) != 0x403 or addend != base:
                die(f"base-slot relocation wrong (type {info & 0xffffffff:#x}, addend {addend:#x})")
            reloc_ok = True
            break
    if not reloc_ok:
        die("no R_AARCH64_RELATIVE grounds the base slot")

    return symbols, base, {"num_symbols": count, "markers_verified": markers_ok,
                           "max_compressed_name": maxname, "base": hex(base),
                           "sequence_crosschecked": True, "base_relocation_verified": True}


# =============================================================== consumer proof
def symbol_extent(symbols, name, base, kernel_size):
    start = symbols[name]
    following = [a for a in getattr(symbols, "all_addresses", symbols.values()) if a > start]
    if not following:
        die(f"cannot bound symbol {name} with a following kallsyms symbol")
    end = min(following)
    if not base <= start < end <= base + kernel_size:
        die(f"symbol {name} extent outside kernel")
    return start, end


def prove_consumer(kernel, symbols, base, prof):
    cc = prof["consumer_cfg"]
    csym = prof["symbols"]["consumer"]
    start, end = symbol_extent(symbols, csym, base, len(kernel))
    if start % 4 or end - start > 4096:
        die("consumer extent misaligned / exceeds decoder budget")
    roles = {r: symbols[n] for r, n in prof["symbols"]["roles"].items()}
    if len(set(roles.values())) != len(roles):
        die("role symbols alias")
    try:
        proof = decode_consumer(kernel[start-base:end-base], start, roles,
                                {n: symbols[n] for n in cc["call_symbols"]},
                                cc["object_access_policy"],
                                {"tail_callees": {symbols[n]: n for n in TAIL_SERVICES if n in symbols},
                                 "globals": {symbols[n]: n for n in TAIL_GLOBALS if n in symbols},
                                 "kernel": (base, kernel)})
    except DecodeError as e:
        die(f"unsupported DSP consumer: {e}")
    proof["consumer_file_offset"] = hex(start - base)
    proof["call_targets_per_block"] = {n: hex(symbols[n]) for n in cc["call_symbols"]}
    return proof


# =============================================================== grammar
def check_grammar(blob, prof):
    g = prof["grammar"]
    if g["require_even_length"] and len(blob) % g["record_size"]:
        die("payload length not a whole number of records")
    if g.get("require_start_book_page_zero") and blob[:2] != b"\x00\x00":
        die("payload does not start at page 0")
    book = page = delays = 0
    i = 0
    while i < len(blob):
        reg, val = blob[i], blob[i + 1]
        if reg == g["delay_opcode"]:
            delays += 1
            if val > g["max_delay_ms"]:
                die(f"delay {val}ms exceeds max")
        elif reg <= g["max_register_address"]:
            if reg == 0x00:
                page = val
            elif reg == 0x7F and page == 0:
                book = val
        else:
            die(f"unsupported pseudo-op/register {reg:#04x} at offset {i} "
                f"(only regs 0x00..{g['max_register_address']:#04x} + delay {g['delay_opcode']:#04x} allowed)")
        i += 2
    if delays > g["max_delay_records"]:
        die(f"too many delay records ({delays})")
    if g.get("require_end_book_page_zero") and (book != 0 or page != 0):
        die(f"payload does not end at book0/page0 (book={book} page={page})")
    return {"delay_records": delays, "final_book": book, "final_page": page,
            "register_write_records": len(blob) // 2 - delays}


# =============================================================== extraction / publish
def extract(boot_path, profile_path, out_dir, capture_id=None):
    # ATOMIC OWNERSHIP CLAIM — the very first side effect, before the profile is even read.
    # Creating the destination fails if it already exists, so ONLY the attempt that created
    # a directory may ever write a generation OR a failure marker into it. A usage error, a
    # malformed profile, or any other failure can therefore never mutate another attempt's
    # output: a pre-existing directory (success- or failure-occupied) raises Usage here and
    # no error handler runs against it. This is a real atomic claim, not an exists()/glob peek.
    outp = Path(out_dir)
    try:
        outp.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise Usage(f"out-dir {out_dir} already exists; use a fresh per-capture destination "
                    f"(this tool only ever writes into a directory it atomically created)")
    profile_bytes = Path(profile_path).read_bytes()
    prof = json.loads(profile_bytes)
    profile_sha = hashlib.sha256(profile_bytes).hexdigest()
    tool_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    vendor_sha = hashlib.sha256(VENDOR.read_bytes()).hexdigest()
    boot = read_immutable(boot_path)
    boot_sha = hashlib.sha256(boot).hexdigest()

    hdr = parse_android(boot, prof)
    kernel = boot[hdr["kernel_offset"]:hdr["kernel_offset"] + hdr["kernel_size"]]
    verify_image(kernel, prof)
    kern_sha = hashlib.sha256(kernel).hexdigest()

    symbols, base, ksmeta = recover_symbols(kernel, prof)
    cproof = prove_consumer(kernel, symbols, base, prof)

    bound = cproof["replay_bound"]; roles = prof["symbols"]["roles"]
    i2c = prof["consumer_cfg"]["dt_amp_i2c"]
    intervals, payloads = [], {}
    for role, sym in roles.items():
        off = symbols[sym] - base
        start, end = symbol_extent(symbols, sym, base, len(kernel))
        if off < 0 or off + bound > len(kernel) or start + bound > end:
            die(f"{role} replay interval exceeds source symbol extent")
        for (a, b) in intervals:
            if not (off + bound <= a or off >= b):
                die(f"{role} interval overlaps another role")
        intervals.append((off, off + bound))
        blob = kernel[off:off + bound]
        gram = check_grammar(blob, prof)
        payloads[role] = {
            "symbol": sym, "symbol_virtual_address": hex(symbols[sym]),
            "kernel_file_offset": hex(off), "boot_a_file_offset": hex(off + hdr["kernel_offset"]),
            "source_extent_bytes": end - start, "replay_bytes": bound, "sha256": hashlib.sha256(blob).hexdigest(),
            "i2c_address": i2c[role], "firmware_name": f"tas5805m_dsp_{role}.bin",
            "grammar": gram, "_bytes": blob,
        }

    # canonical identity manifest: fully determined by inputs (no wall-clock, no mutable
    # strings as the only provenance). Re-running identical inputs yields identical bytes.
    manifest = {
        "scope": prof["scope"],
        "identity": {
            "profile_id": prof["profile_id"],
            "profile_sha256": profile_sha, "tool_sha256": tool_sha,
            "consumer_decoder_sha256": hashlib.sha256((HERE / "aarch64_dsp_consumer.py").read_bytes()).hexdigest(),
            "vendor_parser_sha256": vendor_sha, "tool_version": TOOL_VERSION,
            "capture_id": capture_id,
        },
        "source": {"boot_a_sha256": boot_sha, "kernel_sha256": kern_sha,
                   "android_header": hdr, "kernel_virtual_base": hex(base)},
        "kallsyms_independent_verification": ksmeta,
        "consumer_proof": cproof,
        "replay": {"stride": cproof["stride"], "bound": bound},
        "bootstrap_match": {
            "kernel_sha256": kern_sha == prof["source"].get("bootstrap_kernel_sha256"),
            "boot_a_sha256": boot_sha == prof["source"].get("bootstrap_boot_a_sha256")},
        "roles": {r: {k: v for k, v in p.items() if k != "_bytes"} for r, p in payloads.items()},
    }
    gen = publish(out_dir, payloads, manifest)   # writes canonical manifest to disk first
    manifest = dict(manifest, _published_to=gen)  # runtime hint only; not in the written file
    return manifest


def publish(out_dir, payloads, manifest):
    """Atomic ALL-OR-NOTHING set publication. Build a COMPLETE generation directory in
    a hidden staging dir, fsync every file + the dir, then expose it with ONE directory
    rename into a fresh unique name, and point `current` at it with ONE symlink swap.
    No per-file renames into the public destination, so a reader/crash never sees a
    mixed generation.

    STATUS CONTRACT (what downstream provisioning must trust): the ONLY committed success
    signal is the `current` symlink resolving to a gen-* directory. A gen-* with NO
    `current` is an uncommitted orphan to be ignored (not a success). `audio-unavailable.json`
    with no `current` means fail-closed/unavailable. Consumers must never equate the mere
    existence of a gen-* directory with an approved successful attempt."""
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".gen-", dir=out_dir))
    published = None
    try:
        for role, p in payloads.items():
            fd = os.open(staging / p["firmware_name"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
            with os.fdopen(fd, "wb") as f:
                f.write(p["_bytes"]); f.flush(); os.fsync(f.fileno())
        fd = os.open(staging / "amp-manifest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        with os.fdopen(fd, "w") as f:
            json.dump(manifest, f, indent=2); f.write("\n"); f.flush(); os.fsync(f.fileno())
        dfd = os.open(staging, os.O_RDONLY); os.fsync(dfd); os.close(dfd)
        # expose the complete generation under a fresh unique visible name (one rename)
        final = out_dir / ("gen-" + manifest["source"]["kernel_sha256"][:16] + "-" + staging.name[5:])
        os.replace(staging, final)       # staging was unique (mkdtemp) -> final is fresh
        published = final
        # single atomic pointer swap. Until `current` points at it, this generation is an
        # UNcommitted orphan — never observable — so if the swap itself fails we remove it
        # (removing a never-observable orphan is not "erasing a committed result").
        tmplink = out_dir / ".current.tmp"
        if tmplink.is_symlink() or tmplink.exists():
            tmplink.unlink()
        try:
            os.symlink(final.name, tmplink)
            os.replace(tmplink, out_dir / "current")   # COMMIT POINT: current now observable
        except OSError:
            for lo in final.glob("*"):
                try: lo.unlink()
                except OSError: pass
            try: final.rmdir()
            except OSError: pass
            published = None
            raise
        try:
            dfd = os.open(out_dir, os.O_RDONLY); os.fsync(dfd); os.close(dfd)
        except OSError:
            # current already points at a complete generation; a parent-dir fsync failure
            # here does not un-commit it and must NOT surface as a fail-closed result.
            pass
        return str(final)
    finally:
        if published is None and staging.exists():
            for lo in staging.glob("*"):
                lo.unlink()
            staging.rmdir()


def fail_closed(out_dir, reason):
    """Emit ONLY an audio-unavailable marker, and only into a directory this attempt owns
    that holds no committed generation. If `current` already exists the generation is
    committed/observable, so we add no contradictory marker (a committed result is not
    'no tables emitted'). Staging cleanup belongs to publish()'s own finally, never here
    (each attempt owns its directory exclusively, so there are no other in-flight stagings
    to touch)."""
    out_dir = Path(out_dir)
    if (out_dir / "current").is_symlink() or (out_dir / "current").exists():
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    rec = {"status": "audio-unavailable", "reason": reason, "tool_version": TOOL_VERSION,
           "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "note": "No amp tables emitted. Mandatory provisioning should continue; audio stays inactive."}
    tmp = out_dir / ".audio-unavailable.json.tmp"
    tmp.write_text(json.dumps(rec, indent=2) + "\n")
    os.replace(tmp, out_dir / "audio-unavailable.json")


# =============================================================== self-test
def self_test():
    fx = HERE / "fixtures" / "verified-role-and-replay-profile.json"
    oracle = json.loads(fx.read_text())
    snap = Path("/fast-pool/home-ril3y/agent-mail/boot-diagnostic-20261205/evidence/boot_a-snapshot.img")
    if not snap.exists():
        print("SELF-TEST SKIP: fixture boot_a snapshot not present at", snap); return 0
    out = Path(tempfile.mkdtemp(prefix="amp-selftest-")) / "gen"   # must not pre-exist
    prof = HERE.parent.parent / "profiles" / "mirror-v1.1-tas5806.json"
    m = extract(str(snap), str(prof), str(out))
    want = {p["role"]: p["sha256"] for p in oracle["profiles"]}
    ok = True
    for role, sha in want.items():
        got = m["roles"][role]["sha256"]
        print(f"  {role:8s}: got {got[:16]} want {sha[:16]} {'OK' if got == sha else 'MISMATCH'}")
        ok &= got == sha
    print("  fingerprint:", m["consumer_proof"]["function_fingerprint_sha256"])
    print("  call_sites :", m["consumer_proof"]["call_sites"])
    print("  role_binding:", m["consumer_proof"]["role_binding"])
    print("SELF-TEST", "PASS" if ok else "FAIL", "(output in", out, ")")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--boot-a"); ap.add_argument("--profile"); ap.add_argument("--out-dir")
    ap.add_argument("--capture-id"); ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not (a.boot_a and a.profile and a.out_dir):
        ap.error("--boot-a, --profile, --out-dir required (or --self-test)")
    try:
        m = extract(a.boot_a, a.profile, a.out_dir, a.capture_id)
    except Usage as e:
        print(f"USAGE ERROR (no output written): {e}", file=sys.stderr)
        return 4
    except Unsupported as e:
        fail_closed(a.out_dir, str(e))
        print(f"AUDIO-UNAVAILABLE (fail-closed): {e}", file=sys.stderr)
        return 2
    except Exception as e:  # infrastructure/unexpected: still no success-looking output
        fail_closed(a.out_dir, f"infrastructure error: {type(e).__name__}: {e}")
        print(f"INFRASTRUCTURE FAILURE (fail-closed): {type(e).__name__}: {e}", file=sys.stderr)
        return 3
    print(json.dumps({k: m[k] for k in ("roles", "consumer_proof", "replay", "identity")}, indent=2))
    print("OK: published generation", m["_published_to"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
