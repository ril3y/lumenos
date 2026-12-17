#!/usr/bin/env python3
"""Per-unit amp provisioning using the reviewed offline extractor.

Default is extraction/verification only. --write explicitly permits post-flash
filesystem injection. This is a standalone Linux host tool, NOT lemonshatter's
held Install engine. No generic-image firmware or audio activation is performed.

An extractor refusal before mutation leaves target bytes unchanged, but does
not prove pre-existing audio is inactive. Once a writable mount is attempted,
ANY failure is INCOMPLETE. File readback/unmount do not prove NAND durability.
"""
import argparse
import binascii
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parent.parent / "profiles/mirror-v1.1-tas5806.json"
SECTOR = 512
CHUNK = 4 << 20
MAX_DSP_BYTES = 65536
PINS = {'extractor': '8cc62bdf96c7670e1af6b026fd0218bbfcad498c0d73b1c9482104b681497af4', 'profile': 'f14606b840e0c18ae7b2b94c7f80c4f6c810ba112518d80530db2bb98d1b4792', 'parser': '5ea7a60f8fb15a169d63ccb601b6f9f0ccc5a7e1095d45a5e54f8187c960cf9a', 'decoder': '98329d5229dff5ea4526c7a85a4fad4c3540a8fc6a1963b403676084c387044c'}

ROLES = {"tweeters": ("tas5805m_dsp_tweeters.bin", "registers_tweeters", "0x2c"),
         "woofers": ("tas5805m_dsp_woofers.bin", "registers_woofers", "0x2f")}



class Refused(Exception):
    pass


class AudioUnavailable(Refused):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_regular(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise Refused(f"not a bounded regular file: {path}")
        data = stream.read(limit + 1)
        if len(data) != info.st_size or len(data) > limit:
            raise Refused(f"file changed/oversized: {path}")
        return data


def save_new(path, data, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def receipt(work, data):
    tmp = work / (".receipt-" + uuid.uuid4().hex)
    save_new(tmp, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())
    os.replace(tmp, work / "receipt.json")
    sync_dir(work)


def target_identity(stream):
    info = os.fstat(stream.fileno())
    if stat.S_ISBLK(info.st_mode):
        size = struct.unpack("<Q", fcntl.ioctl(stream.fileno(), 0x80081272, bytes(8)))[0]
        sector = struct.unpack("<I", fcntl.ioctl(stream.fileno(), 0x1268, bytes(4)))[0]
        seq = struct.unpack("<Q", fcntl.ioctl(stream.fileno(), 0x80081280, bytes(8)))[0]
        if sector != SECTOR:
            raise Refused("this supported profile requires 512-byte logical sectors")
        return {"kind": "block", "devnum": info.st_rdev, "diskseq": seq, "size": size}
    if stat.S_ISREG(info.st_mode):
        return {"kind": "image", "dev": info.st_dev, "inode": info.st_ino, "size": info.st_size}
    raise Refused("target must be a whole block device or a regular offline image")


def refuse_active_block(identity, work, sys_dev=Path("/sys/dev/block"),
                        mountinfo=Path("/proc/self/mountinfo"), swaps=Path("/proc/swaps")):
    """Fail-closed local in-use backstop, NOT universal raw-writer exclusion."""
    if identity["kind"] != "block":
        return
    number = identity["devnum"]
    disk = (sys_dev / f"{os.major(number)}:{os.minor(number)}").resolve(strict=True)
    try:
        (disk / "partition").stat()
    except FileNotFoundError:
        pass
    else:
        raise Refused("target must be the whole UMS disk")
    nodes = [disk]
    for child in disk.iterdir():
        try:
            marker = (child / "partition").stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if not stat.S_ISREG(marker.st_mode):
            raise Refused("invalid partition marker")
        nodes.append(child)
    numbers = set()
    for node in nodes:
        value = (node / "dev").read_text().strip()
        if not re.fullmatch(r"[0-9]+:[0-9]+", value):
            raise Refused("malformed sysfs devnum")
        major, minor = map(int, value.split(":"))
        numbers.add(os.makedev(major, minor))
        if any((node / "holders").iterdir()):
            raise Refused("target or partition has block holders")
    if number not in numbers or work.stat().st_dev in numbers:
        raise Refused("invalid target inventory or work directory on target")
    for line in mountinfo.read_text().splitlines():
        fields = line.split()
        try:
            separator = fields.index("-")
        except ValueError:
            raise Refused("malformed mount inventory")
        if separator < 6 or len(fields) < separator + 4 or not re.fullmatch(r"[0-9]+:[0-9]+", fields[2]):
            raise Refused("malformed mount inventory")
        if os.makedev(*map(int, fields[2].split(":"))) in numbers:
            raise Refused("target filesystem is mounted")
    rows = swaps.read_text().splitlines()
    if not rows or rows[0].split() != ["Filename", "Type", "Size", "Used", "Priority"]:
        raise Refused("malformed swap inventory")
    for row in rows[1:]:
        fields = row.split()
        if len(fields) != 5 or fields[1] not in ("file", "partition") or not fields[2].isdigit() or not fields[3].isdigit():
            raise Refused("malformed swap entry")
        int(fields[4])
        path = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[0])
        backing = os.stat(path)
        backing_number = backing.st_rdev if stat.S_ISBLK(backing.st_mode) else backing.st_dev
        if backing_number in numbers:
            raise Refused("target backs active swap")


def read_at(stream, offset, length, total):
    if offset < 0 or length < 0 or offset + length > total:
        raise Refused("read interval exceeds target")
    stream.seek(offset)
    data = bytearray()
    while len(data) < length:
        chunk = stream.read(min(CHUNK, length - len(data)))
        if not chunk:
            raise Refused("short target read")
        data.extend(chunk)
    return bytes(data)


def read_gpt(stream, total):
    header = read_at(stream, SECTOR, SECTOR, total)
    if header[:8] != b"EFI PART":
        raise Refused("no primary GPT")
    size = struct.unpack_from("<I", header, 12)[0]
    if not 92 <= size <= SECTOR or struct.unpack_from("<I", header, 8)[0] != 0x10000 or struct.unpack_from("<Q", header, 24)[0] != 1:
        raise Refused("unsupported GPT header size")
    check = bytearray(header[:size])
    check[16:20] = bytes(4)
    if binascii.crc32(check) != struct.unpack_from("<I", header, 16)[0]:
        raise Refused("GPT header CRC mismatch")
    lba, count, entry_size = struct.unpack_from("<QII", header, 72)
    first_usable, last_usable = struct.unpack_from("<QQ", header, 40)
    if not 1 <= count <= 4096 or entry_size < 128 or entry_size % 8 or count * entry_size > (1 << 20):
        raise Refused("unsupported/unbounded GPT entry geometry")
    if lba < 2 or lba * SECTOR + count * entry_size > first_usable * SECTOR or first_usable > last_usable or (last_usable + 1) * SECTOR > total:
        raise Refused("GPT metadata/usable intervals exceed target")
    table = read_at(stream, lba * SECTOR, count * entry_size, total)
    if binascii.crc32(table) != struct.unpack_from("<I", header, 88)[0]:
        raise Refused("GPT table CRC mismatch")
    parts, ranges, guids = {}, [], set()
    for i in range(count):
        entry = table[i * entry_size:(i + 1) * entry_size]
        if entry[:16] == bytes(16):
            continue
        first, last = struct.unpack_from("<QQ", entry, 32)
        name = entry[56:128].decode("utf-16-le").split("\0")[0]
        guid = entry[16:32]
        if not name or name in parts or guid == bytes(16) or guid in guids or first > last:
            raise Refused("ambiguous/invalid GPT partition")
        offset, length = first * SECTOR, (last - first + 1) * SECTOR
        if first < first_usable or last > last_usable or offset < 1 << 20 or offset + length > total or any(offset < b and offset + length > a for a, b in ranges):
            raise Refused("overlapping/out-of-bounds GPT partition")
        ranges.append((offset, offset + length))
        guids.add(guid)
        parts[name] = {"number": i + 1, "offset": offset, "bytes": length, "guid": guid.hex()}
    if parts.get("boot_a", {}).get("number") != 3 or parts.get("userdata", {}).get("number") != 9:
        raise Refused("unsupported Mirror partition roles/indexes")
    if not 0 < parts["boot_a"]["bytes"] <= 256 << 20:
        raise Refused("unsupported boot_a size")
    return parts


def snapshot_boot(stream, part, total, destination, emit):
    data = read_at(stream, part["offset"], part["bytes"], total)
    if data[:8] != b"ANDROID!":
        raise Refused("boot_a is not an Android image")
    save_new(destination, data)
    emit("source", "verified", {"bytes": len(data), "sha256": sha(data)})
    return data


def source_info(boot):
    if len(boot) < 64 or boot[:8] != b"ANDROID!":
        raise Refused("invalid source header")
    values = struct.unpack_from("<10I", boot, 8)
    size, ramdisk, page, version = values[0], values[2], values[7], values[8]
    if version not in (0, 1, 2) or not 2048 <= page <= 65536 or page & (page - 1) or not 64 <= size <= len(boot) - page:
        raise Refused("unsupported source kernel bounds")
    kernel = boot[page:page + size]
    if kernel[56:60] != b"ARM\x64":
        raise Refused("unsupported source kernel format")
    return kernel, {"header_version": version, "page_size": page, "kernel_offset": page,
                    "kernel_size": size, "ramdisk_size": ramdisk}


def trusted_inputs(extractor, profile):
    paths = {"extractor": Path(extractor), "profile": Path(profile),
             "parser": Path(extractor).parent / "vendor/vmlinux_to_elf_kallsyms.py",
             "decoder": Path(extractor).parent / "aarch64_dsp_consumer.py"}
    data = {name: read_regular(path, 4 << 20) for name, path in paths.items()}
    for name, content in data.items():
        if sha(content) != PINS[name]:
            raise Refused(f"unreviewed {name} identity (update reviewed pins deliberately)")
    return data


def require_write_privilege():
    if sys.platform != "linux" or os.geteuid() != 0:
        raise Refused("--write requires a Linux root host; default extraction needs read access only")


def run_extractor(inputs, boot_path, work, capture_id, run=subprocess.run):
    # Run private copies of EXACT trusted bytes, not paths re-read after hashing.
    tools = work / "trusted"
    (tools / "vendor").mkdir(parents=True, mode=0o700)
    for key, name in (("extractor", "extract-amp-profile.py"), ("profile", "profile.json"),
                      ("parser", "vendor/vmlinux_to_elf_kallsyms.py"),
                      ("decoder", "aarch64_dsp_consumer.py")):
        save_new(tools / name, inputs[key], 0o400)
    out = work / "tables"  # must NOT pre-exist; extractor claims it atomically
    proc = run([sys.executable, "-I", str(tools / "extract-amp-profile.py"),
                "--boot-a", str(boot_path), "--profile", str(tools / "profile.json"),
                "--out-dir", str(out), "--capture-id", capture_id],
               capture_output=True, text=True, timeout=180)
    save_new(work / "extractor.log", (proc.stdout + proc.stderr).encode())
    if proc.returncode:
        raise AudioUnavailable("reviewed extractor declined this source; existing audio state is unknown")
    # The producer's captured pipe output is an additional anchor outside the
    # candidate manifest. A rewritten manifest cannot swap roles/offsets while
    # merely repeating public tool/profile strings.
    produced, end = json.JSONDecoder().raw_decode(proc.stdout.lstrip())
    tail = proc.stdout.lstrip()[end:].strip()
    prefix = "OK: published generation "
    if not isinstance(produced, dict) or set(produced) != {"roles", "consumer_proof", "replay", "identity"} or not tail.startswith(prefix) or "\n" in tail:
        raise Refused("unexpected reviewed producer output")
    return out, {**produced, "published": tail[len(prefix):]}


def verified_generation(out, boot, capture_id, producer):
    # current MUST be a symlink to one directly contained committed generation.
    link = out / "current"
    if (out / "audio-unavailable.json").exists() or not link.is_symlink():
        raise AudioUnavailable("no unambiguous committed current generation")
    target = os.readlink(link)
    if not re.fullmatch(r"gen-[a-f0-9]{16}-[A-Za-z0-9_-]+", target):
        raise Refused("current is not a contained generation basename")
    generation = out / target
    if not stat.S_ISDIR(generation.lstat().st_mode):
        raise Refused("generation must be a directory, not a symlink")
    if generation.resolve(strict=True) != Path(producer["published"]).resolve(strict=True):
        raise Refused("current differs from the trusted producer's committed generation")
    raw = read_regular(generation / "amp-manifest.json", 256 << 10)
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise Refused("duplicate manifest key")
            result[key] = value
        return result
    manifest = json.loads(raw, object_pairs_hook=unique_object)
    for field in ("roles", "consumer_proof", "replay", "identity"):
        if manifest.get(field) != producer[field]:
            raise Refused("candidate roles/proof/replay/identity differ from trusted producer source output")
    expected = {"profile_id": "mirror-v1.1-tas5806", "profile_sha256": PINS["profile"],
                "tool_sha256": PINS["extractor"], "vendor_parser_sha256": PINS["parser"],
                "tool_version": "0.4.0", "capture_id": capture_id, "consumer_decoder_sha256": PINS["decoder"]}
    if manifest.get("identity") != expected:
        raise Refused("manifest identity does not match trusted invocation")
    kernel, header = source_info(boot)
    src = manifest.get("source", {})
    if src.get("boot_a_sha256") != sha(boot) or src.get("kernel_sha256") != sha(kernel) or src.get("android_header") != header:
        raise Refused("manifest source does not match this captured boot_a")
    proof = manifest.get("consumer_proof", {})
    coff, flen = int(proof["consumer_file_offset"], 16), proof["function_length"]
    observed_fp = proof.get("function_fingerprint_sha256")
    if (type(flen) is not int or not 4 <= flen <= 4096 or coff < 0 or coff + flen > len(kernel)
            or not isinstance(observed_fp, str) or not re.fullmatch(r"[0-9a-f]{64}", observed_fp)
            or sha(kernel[coff:coff + flen]) != observed_fp
            or proof.get("decoder") != "bounded-aarch64-semantic-v1"):
        raise Refused("consumer proof/source binding mismatch")
    replay = manifest.get("replay", {})
    bound = replay.get("bound")
    if (type(bound) is not int or not 2 <= bound <= MAX_DSP_BYTES or bound % 2
            or replay != {"stride": 2, "bound": bound}
            or proof.get("replay_bound") != bound or proof.get("stride") != 2
            or set(manifest.get("roles", {})) != set(ROLES)):
        raise Refused("wrong decoded replay contract or role set")
    payloads, ranges = {}, []
    base = int(src["kernel_virtual_base"], 16)
    for role, (name, symbol, address) in ROLES.items():
        meta = manifest["roles"][role]
        if meta.get("firmware_name") != name or meta.get("symbol") != symbol or meta.get("i2c_address") != address or meta.get("replay_bytes") != bound:
            raise Refused(f"invalid role/name/extent: {role}")
        payload = read_regular(generation / name, bound)
        off = int(meta["kernel_file_offset"], 16)
        if meta.get("symbol_virtual_address") != hex(base + off) or proof.get("role_binding", {}).get(role) != hex(base + off):
            raise Refused("role pointer/base binding mismatch")
        extent = meta.get("source_extent_bytes")
        if type(extent) is not int or extent < bound or extent > len(kernel) - off:
            raise Refused("role replay exceeds its recovered symbol extent")
        if off < 0 or off + bound > len(kernel) or meta.get("boot_a_file_offset") != hex(header["kernel_offset"] + off):
            raise Refused("payload source bounds mismatch")
        if len(payload) != bound or sha(payload) != meta.get("sha256") or payload != kernel[off:off + bound]:
            raise Refused("payload does not match manifest AND captured source")
        if any(off < b and off + bound > a for a, b in ranges):
            raise Refused("role extents overlap")
        ranges.append((off, off + bound))
        payloads[name] = payload  # retain; never reopen generation files for writes
    return payloads, sha(raw)


def check_clean_root(stream, root, total):
    sb = read_at(stream, root["offset"] + 1024, 1024, total)
    if sb[56:58] != b"\x53\xef" or sb[120:136].rstrip(b"\0") != b"MIRRORROOT":
        raise Refused("userdata is not a MIRRORROOT ext4 image")
    if struct.unpack_from("<H", sb, 58)[0] != 1 or struct.unpack_from("<I", sb, 96)[0] & 4:
        raise Refused("root filesystem is not clean; refusing journal recovery/injection")
    log_size = struct.unpack_from("<I", sb, 24)[0]
    blocks = struct.unpack_from("<I", sb, 4)[0]
    if struct.unpack_from("<I", sb, 96)[0] & 0x80:
        blocks += struct.unpack_from("<I", sb, 0x150)[0] << 32
    if log_size > 6 or blocks == 0 or blocks * (1024 << log_size) > root["bytes"]:
        raise Refused("root filesystem geometry exceeds userdata")


def firmware_dir(root, create):
    # Debian merged-/usr is the ONLY accepted symlink traversal. All remaining
    # traversal and files use dirfds with O_NOFOLLOW.
    link = root / "lib"
    if link.is_symlink():
        if os.readlink(link) not in ("usr/lib", "/usr/lib"):
            raise Refused("unsupported lib symlink")
        parts = ("usr", "lib", "firmware")
    else:
        parts = ("lib", "firmware")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_existing(fd, name, limit=1 << 20):
    try:
        source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(source, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise Refused("destination is not a bounded regular file")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise Refused("destination changed during read")
        return data


def install_pair(root, payloads, work, owner=(0, 0)):
    fd = firmware_dir(root, create=True)
    temps = []
    try:
        # Inspect BOTH destinations and persist host preimages before replacing either.
        for name in sorted(payloads):
            prior = read_existing(fd, name)
            if prior is not None:
                save_new(work / ("preimage-" + name), prior)
        sync_dir(work)
        for name, data in sorted(payloads.items()):
            tmp = "." + name + "." + uuid.uuid4().hex
            target = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=fd)
            temps.append(tmp)
            with os.fdopen(target, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fchown(stream.fileno(), *owner)
                os.fchmod(stream.fileno(), 0o644)
                os.fsync(stream.fileno())
        for tmp, name in zip(temps, sorted(payloads)):
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
        for name, expected in payloads.items():
            if read_existing(fd, name) != expected:
                raise Refused("installed file readback mismatch")
    finally:
        for tmp in temps:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass
        os.close(fd)


def verify_pair(root, payloads):
    fd = firmware_dir(root, create=False)
    try:
        if any(read_existing(fd, name) != data for name, data in payloads.items()):
            raise Refused("fresh read-only mount payload mismatch")
    finally:
        os.close(fd)


def mount_root(stream, root, mnt, readonly, run=subprocess.run):
    # Preserve the held target object across pathname reuse. -c prevents mount
    # from resolving this proc-fd path back to a new /dev/sdX incarnation.
    source = f"/proc/{os.getpid()}/fd/{stream.fileno()}"
    options = ("ro" if readonly else "rw") + f",noload,nodev,nosuid,noexec,offset={root['offset']},sizelimit={root['bytes']}"
    run(["mount", "--no-canonicalize", "-t", "ext4", "-o", options, source, str(mnt)],
        check=True, capture_output=True, text=True, timeout=60)


def unmount_root(mnt, run=subprocess.run):
    errors = []
    for command in (["sync", "-f", str(mnt)], ["umount", str(mnt)]):
        try:
            run(command, check=True, capture_output=True, text=True, timeout=60)
        except BaseException as error:
            errors.append(str(error))
    if errors:
        raise RuntimeError("checked sync/unmount failed: " + "; ".join(errors))


def provision(stream, root, payloads, work, mark_mutation, run=subprocess.run):
    mnt = work / "root"
    mnt.mkdir()
    mark_mutation()  # rw mount itself may modify metadata, even if mount reports failure
    try:
        mount_root(stream, root, mnt, False, run=run)
        install_pair(mnt, payloads, work)
    finally:
        # Also attempt cleanup when a timed-out mount may have completed.
        unmount_root(mnt, run=run)
    try:
        mount_root(stream, root, mnt, True, run=run)
        verify_pair(mnt, payloads)
    finally:
        unmount_root(mnt, run=run)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device")
    parser.add_argument("--profile", default=str(PROFILE))
    parser.add_argument("--extractor", default=str(HERE / "extract-amp-profile.py"))
    parser.add_argument("--work-dir", help="private durable host work parent; never the target filesystem")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="permit post-flash mount/injection")
    mode.add_argument("--dry-run", action="store_true", help="explicit spelling of the safe default")
    parser.add_argument("--events-json", action="store_true")
    args = parser.parse_args(argv)
    record = {"schema_version": 1, "state": "preflight", "write_requested": args.write,
              "capture_id": "amp-install-" + uuid.uuid4().hex}
    work, mutation = None, False

    def emit(stage, state, details=None):
        if args.events_json:
            print(json.dumps({"stage": stage, "state": state, "details": details or {}}, sort_keys=True), flush=True)
        else:
            print(f">>> {stage}: {state}" + (" " + json.dumps(details, sort_keys=True) if details else ""), flush=True)

    def mutated():
        nonlocal mutation
        mutation = True
        record["state"] = "incomplete"
        receipt(work, record)  # durable intent BEFORE writable mount

    try:
        if args.write:
            require_write_privilege()
        inputs = trusted_inputs(args.extractor, args.profile)
        parent = Path(args.work_dir) if args.work_dir else (
            Path("/var/lib/lemonshatter/amp-provision") if args.write else Path.home() / ".local/state/lemonshatter/amp-provision")
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise Refused("work parent must be an owned private directory (0700)")
        work = Path(tempfile.mkdtemp(prefix="capture-", dir=parent))
        record["work"] = str(work)
        fd = os.open(args.device, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb", buffering=0) as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            identity = target_identity(stream)
            record["target"] = identity
            refuse_active_block(identity, work)
            parts = read_gpt(stream, identity["size"])
            emit("source", "reading")
            boot = snapshot_boot(stream, parts["boot_a"], identity["size"], work / "boot_a.img", emit)
            emit("extract", "extracting")
            out, producer = run_extractor(inputs, work / "boot_a.img", work, record["capture_id"])
            emit("verify", "verifying")
            payloads, manifest_hash = verified_generation(out, boot, record["capture_id"], producer)
            record.update(source_sha256=sha(boot), amp_manifest_sha256=manifest_hash,
                          payloads={name: {"bytes": len(data), "sha256": sha(data)} for name, data in payloads.items()})
            if target_identity(stream) != identity or read_gpt(stream, identity["size"]) != parts:
                raise Refused("target identity/GPT changed during extraction")
            if not args.write:
                record["state"] = "verified-dry-run"
                receipt(work, record)
                emit("audio", "verified-dry-run", {"work": str(work), "target_bytes_written": 0})
                return 0
            refuse_active_block(identity, work)
            check_clean_root(stream, parts["userdata"], identity["size"])
            emit("audio", "installing")
            provision(stream, parts["userdata"], payloads, work, mutated)
            if target_identity(stream) != identity or read_gpt(stream, identity["size"]) != parts:
                raise Refused("target identity/GPT changed during provisioning")
            record["state"] = "installed-files-verified"
            record["durability"] = "host filesystem verification only; device flush/power-loss persistence unproven"
            receipt(work, record)
            emit("audio", record["state"], {"work": str(work), "durability": record["durability"]})
            return 0
    except BaseException as error:
        state = "INCOMPLETE" if mutation else ("audio-unavailable" if isinstance(error, AudioUnavailable) else "REFUSED")
        record.update(state=state, error=str(error))
        if work:
            try:
                receipt(work, record)
            except OSError as failure:
                print(f"cannot persist failure receipt: {failure}", file=sys.stderr)
        emit("audio", state, {"reason": str(error), "work": str(work) if work else None})
        if mutation:
            print("INCOMPLETE: target MAY be modified; do not reboot until inspected/repaired.", file=sys.stderr)
        else:
            print("No target bytes were written. Pre-existing audio state is unknown.", file=sys.stderr)
        return 3 if mutation else (1 if isinstance(error, AudioUnavailable) else 2)


if __name__ == "__main__":
    sys.exit(main())
