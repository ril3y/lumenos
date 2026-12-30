/*
 * LumenOS A/B initramfs /init (layout ab-1). Static, no shell.
 *
 *  1. mount /proc /sys /dev
 *  2. read lumenos.slot=a|b and lumenos.datauuid=<ext4 UUID> (both required) from the
 *     kernel command line; boot.scr bakes the UUID of the filesystem the installer made
 *  3. wait for exactly one partition holding an ext4 with that UUID (never just the first
 *     partition named "userdata": a removable disk could carry that name), require the
 *     filesystem to end at least 1 MiB before the partition end (the boot control copies
 *     live there), and mount it (ext4, rw) at /userdata
 *  4. open /userdata/slots/<slot>/root.img without following links or blocking, require a
 *     regular file, attach it to a loop device read-only and mount it
 *     at /newroot (squashfs or erofs, whichever the kernel recognises)
 *  5. overlay each persistent directory (etc var home root opt/lumenos) with its
 *     upper/work in /userdata/data/<name>/, shared across slots
 *  6. move /userdata to /newroot/lumenos/userdata, /proc /sys /dev into /newroot,
 *     make /newroot the root, exec /sbin/init
 *
 * Any failure prints one "lumenos-init: FAILED ..." line and reboots after 10 s:
 * the boot counter in boot.scr then moves a failing trial back to the active slot.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/loop.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

#define USERDATA "/userdata"
#define NEWROOT "/newroot"

/*
 * /var as a whole is per slot: its writable layer lives in /slots/<x>/var, which the
 * updater deletes with the rest of the slot directory, so a new slot never sees the old
 * slot's package database or caches. Only these directories carry over between slots
 * (layer in /data/<dir>/). usr/lib/firmware carries the per-unit Wi-Fi and Bluetooth
 * files lemonshatter composes at install. The var/... entries sit on top of the per-slot /var and are
 * created there if the image lacks them, so a service that makes them later still
 * persists.
 */
static const char *const PERSIST[] = {
	"etc", "home", "root", "opt/lumenos",
	"usr/lib/firmware",    /* per-unit Wi-Fi/BT firmware composed at install */
	"var/log", "var/lib/lumenos", "var/lib/NetworkManager", "var/lib/bluetooth",
	"var/lib/systemd",
	/* Owner state: keys, sign-in, TLS identity, settings and updater records. Losing any of
	 * these on an OS update would sign the owner out, change the HTTPS certificate, reset
	 * service choices or desynchronise the UI updater from /opt/lumenos. Every StateDirectory
	 * in the image must be listed here or in tests/test_ab_persistence.py's PER_SLOT. */
	"var/lib/lumenos-control", "var/lib/lumenos-control-bootstrap", "var/lib/lumenos-control-tls",
	"var/lib/lumenos-control-updates", "var/lib/lumenos-service-control", "var/lib/lumenos-update",
	"var/lib/lumenos-wakeword", "var/lib/lumenos-kiosk", "var/lib/mirror-firstboot",
	"var/lib/private/lumenos-camera",
};

static void fail(const char *fmt, ...)
{
	va_list ap;
	fprintf(stderr, "lumenos-init: FAILED ");
	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
	fprintf(stderr, " (errno %d: %s); rebooting in 10 s\n", errno, strerror(errno));
	sync();
	sleep(10);
	reboot(RB_AUTOBOOT);
	_exit(1);
}

static void note(const char *fmt, ...)
{
	va_list ap;
	fprintf(stderr, "lumenos-init: ");
	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
	fputc('\n', stderr);
}

static void mkdirs(const char *path, mode_t mode)
{
	char buf[512];
	if (snprintf(buf, sizeof buf, "%s", path) >= (int)sizeof buf)
		fail("path too long: %s", path);
	for (char *p = buf + 1; *p; p++) {
		if (*p == '/') {
			*p = 0;
			if (mkdir(buf, mode) && errno != EEXIST)
				fail("mkdir %s", buf);
			*p = '/';
		}
	}
	if (mkdir(buf, mode) && errno != EEXIST)
		fail("mkdir %s", buf);
}

static int is_dir(const char *path)
{
	struct stat st;
	return lstat(path, &st) == 0 && S_ISDIR(st.st_mode);
}

/* DynamicUser StateDirectory backing only. The public path must remain systemd's symlink.
 * Parent/layer/work are root-private; an existing upper keeps its owner for systemd's idmap/chown. */
static int secure_dir(const char *path, int root_owner)
{
	int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		return -1;
	int error = (root_owner && fchown(fd, 0, 0)) || fchmod(fd, 0700);
	int saved = errno;
	if (close(fd) && !error)
		return -1;
	errno = saved;
	return error ? -1 : 0;
}

/* Value of key= in the kernel command line, or NULL. */
static char *cmdline_value(const char *cmdline, const char *key)
{
	size_t klen = strlen(key);
	for (const char *p = cmdline; *p;) {
		while (*p == ' ' || *p == '\n')
			p++;
		const char *end = p + strcspn(p, " \n");
		if ((size_t)(end - p) > klen && !strncmp(p, key, klen) && p[klen] == '=')
			return strndup(p + klen + 1, end - p - klen - 1);
		p = end;
	}
	return NULL;
}

#define CONTROL_RESERVE (1ULL << 20)   /* lumenos-abctl: the last MiB is the boot counter's */

static uint32_t le32(const unsigned char *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

static int parse_uuid(const char *text, unsigned char out[16])
{
	int n = 0;
	for (const char *p = text; *p; p++) {
		if (*p == '-')
			continue;
		if (n == 32 || !isxdigit((unsigned char)p[0]))
			return -1;
		int v = isdigit((unsigned char)*p) ? *p - '0' : (tolower((unsigned char)*p) - 'a' + 10);
		out[n / 2] = n % 2 ? out[n / 2] | v : v << 4;
		n++;
	}
	return n == 32 && strlen(text) == 36 ? 0 : -1;
}

/*
 * Count partitions holding an ext4 whose UUID is `uuid`; the last match goes to out.
 * *overlap is set if that filesystem reaches into the partition's last CONTROL_RESERVE bytes.
 */
static int find_filesystem(const unsigned char uuid[16], char *out, size_t outlen, int *overlap)
{
	DIR *d = opendir("/sys/class/block");
	int found = 0;
	struct dirent *e;
	if (!d)
		return -1;
	while ((e = readdir(d))) {
		char path[300], buf[1024], devname[128] = "";
		unsigned char sb[1024];
		if (e->d_name[0] == '.')
			continue;
		snprintf(path, sizeof path, "/sys/class/block/%s/partition", e->d_name);
		if (access(path, F_OK))
			continue;                      /* whole disks are never the data filesystem */
		snprintf(path, sizeof path, "/sys/class/block/%s/uevent", e->d_name);
		FILE *f = fopen(path, "r");
		if (!f)
			continue;
		while (fgets(buf, sizeof buf, f)) {
			buf[strcspn(buf, "\n")] = 0;
			if (!strncmp(buf, "DEVNAME=", 8) && strlen(buf + 8) < sizeof devname)
				memcpy(devname, buf + 8, strlen(buf + 8) + 1);
		}
		fclose(f);
		if (!devname[0])
			continue;
		char node[160];
		snprintf(node, sizeof node, "/dev/%s", devname);
		int fd = open(node, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0)
			continue;
		ssize_t got = pread(fd, sb, sizeof sb, 1024);
		close(fd);
		if (got != (ssize_t)sizeof sb || sb[0x38] != 0x53 || sb[0x39] != 0xef || memcmp(sb + 0x68, uuid, 16))
			continue;
		unsigned long long blocks = le32(sb + 0x04);
		if (le32(sb + 0x60) & 0x80)                    /* INCOMPAT_64BIT */
			blocks |= (unsigned long long)le32(sb + 0x150) << 32;
		unsigned long long fs_bytes = blocks << (10 + le32(sb + 0x18));
		unsigned long long sectors = 0;
		snprintf(path, sizeof path, "/sys/class/block/%s/size", e->d_name);
		f = fopen(path, "r");
		if (!f || fscanf(f, "%llu", &sectors) != 1)
			sectors = 0;
		if (f)
			fclose(f);
		*overlap = sectors * 512 < CONTROL_RESERVE || fs_bytes > sectors * 512 - CONTROL_RESERVE;
		found++;
		snprintf(out, outlen, "%s", node);
	}
	closedir(d);
	return found;
}

static int open_beneath(int dir, const char *name, int flags)
{
	int fd = openat(dir, name, flags | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		fail("open %s (no links allowed)", name);
	return fd;
}

static void loop_mount_root(const char *slot)
{
	char image[64];
	snprintf(image, sizeof image, USERDATA "/slots/%s/root.img", slot);
	int ctl = open("/dev/loop-control", O_RDWR | O_CLOEXEC);
	if (ctl < 0)
		fail("open /dev/loop-control");
	int n = ioctl(ctl, LOOP_CTL_GET_FREE);
	if (n < 0)
		fail("LOOP_CTL_GET_FREE");
	close(ctl);
	char dev[32];
	snprintf(dev, sizeof dev, "/dev/loop%d", n);
	/* Walk the path without following links; never block on a FIFO or device. */
	int top = open_beneath(AT_FDCWD, USERDATA, O_RDONLY | O_DIRECTORY);
	int slots = open_beneath(top, "slots", O_RDONLY | O_DIRECTORY);
	int dir = open_beneath(slots, slot, O_RDONLY | O_DIRECTORY);
	int backing = open_beneath(dir, "root.img", O_RDONLY | O_NONBLOCK);
	close(top); close(slots); close(dir);
	struct stat st;
	if (fstat(backing, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0)
		fail("%s is not a non-empty regular file", image);
	int loop = open(dev, O_RDONLY | O_CLOEXEC);
	if (loop < 0)
		fail("open %s", dev);
	struct loop_config cfg;
	memset(&cfg, 0, sizeof cfg);
	cfg.fd = backing;
	cfg.info.lo_flags = LO_FLAGS_READ_ONLY | LO_FLAGS_AUTOCLEAR;
	if (ioctl(loop, LOOP_CONFIGURE, &cfg))
		fail("LOOP_CONFIGURE %s", dev);
	close(backing);
	static const char *const types[] = {"squashfs", "erofs"};
	for (size_t i = 0; i < sizeof types / sizeof *types; i++) {
		if (!mount(dev, NEWROOT, types[i], MS_RDONLY | MS_NODEV, NULL)) {
			note("root %s (%s on %s, read-only)", image, types[i], dev);
			close(loop);   /* the mount holds the device; AUTOCLEAR frees it on umount */
			return;
		}
	}
	fail("mount %s (neither erofs nor squashfs)", dev);
}

static void overlay(const char *name, const char *layer)
{
	char lower[256], upper[256], work[256], opts[1024];
	int camera_private = !strcmp(name, "var/lib/private/lumenos-camera");
	if (camera_private) {
		mkdirs(NEWROOT "/var/lib/private", 0700);
		if (secure_dir(NEWROOT "/var/lib/private", 1))
			fail("camera private root parent");
		mkdirs(USERDATA "/data/var/lib/private", 0700);
		if (secure_dir(USERDATA "/data/var/lib/private", 1))
			fail("camera private userdata parent");
		mkdirs(layer, 0700);
		if (secure_dir(layer, 1))
			fail("camera private layer");
	}
	snprintf(lower, sizeof lower, NEWROOT "/%s", name);
	if (!is_dir(lower)) {
		if (strncmp(name, "var/", 4)) {
			note("no /%s in this root; not overlaid", name);
			return;
		}
		mkdirs(lower, camera_private ? 0700 : 0755); /* inside the writable per-slot /var */
	}
	snprintf(upper, sizeof upper, "%s/upper", layer);
	snprintf(work, sizeof work, "%s/work", layer);
	mkdirs(upper, camera_private ? 0700 : 0755);
	mkdirs(work, 0700);
	if (camera_private && (secure_dir(lower, 1) || secure_dir(upper, 0) || secure_dir(work, 1)))
		fail("camera private lower/upper/work");
	snprintf(opts, sizeof opts, "lowerdir=%s,upperdir=%s,workdir=%s", lower, upper, work);
	if (mount("overlay", lower, "overlay", MS_NODEV, opts))
		fail("overlay /%s", name);
}

static void persist(const char *name)
{
	char layer[256];
	snprintf(layer, sizeof layer, USERDATA "/data/%s", name);
	overlay(name, layer);
}

static void move(const char *from, const char *to)
{
	if (mount(from, to, NULL, MS_MOVE, NULL))
		fail("move %s to %s", from, to);
}

int main(void)
{
	mkdirs("/proc", 0555);
	mkdirs("/sys", 0555);
	mkdirs("/dev", 0755);
	if (mount("proc", "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL))
		fail("mount /proc");
	if (mount("sysfs", "/sys", "sysfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL))
		fail("mount /sys");
	if (mount("devtmpfs", "/dev", "devtmpfs", MS_NOSUID, "mode=0755"))
		fail("mount /dev");

	char cmdline[4096] = "";
	int fd = open("/proc/cmdline", O_RDONLY);
	if (fd < 0 || read(fd, cmdline, sizeof cmdline - 1) < 0)
		fail("read /proc/cmdline");
	close(fd);
	char *slot = cmdline_value(cmdline, "lumenos.slot");
	char *uuid_text = cmdline_value(cmdline, "lumenos.datauuid");
	unsigned char uuid[16];
	if (!slot || (strcmp(slot, "a") && strcmp(slot, "b")))
		fail("lumenos.slot=a|b missing from the kernel command line");
	if (!uuid_text || parse_uuid(uuid_text, uuid))
		fail("lumenos.datauuid=<ext4 UUID> missing or malformed on the kernel command line");
	note("slot %s, data filesystem %s", slot, uuid_text);

	char dev[160];
	int found = 0, overlap = 0;
	for (int i = 0; i < 100 && found == 0; i++) {   /* like rootwait: up to 10 s */
		found = find_filesystem(uuid, dev, sizeof dev, &overlap);
		if (found == 0)
			usleep(100000);
	}
	if (found != 1)
		fail("%d filesystems with UUID %s (need exactly one)", found, uuid_text);
	if (overlap)
		fail("data filesystem on %s reaches into the boot control area (last 1 MiB)", dev);

	mkdirs(USERDATA, 0755);
	if (mount(dev, USERDATA, "ext4", MS_NOATIME | MS_NODEV, NULL))
		fail("mount %s (ext4) at " USERDATA, dev);

	mkdirs(NEWROOT, 0755);
	loop_mount_root(slot);

	{
		char layer[256];
		snprintf(layer, sizeof layer, USERDATA "/slots/%s/var", slot);
		overlay("var", layer);
	}
	for (size_t i = 0; i < sizeof PERSIST / sizeof *PERSIST; i++)
		persist(PERSIST[i]);

	if (!is_dir(NEWROOT "/lumenos/userdata"))
		fail("root image lacks /lumenos/userdata");
	move(USERDATA, NEWROOT "/lumenos/userdata");
	move("/dev", NEWROOT "/dev");
	move("/proc", NEWROOT "/proc");
	move("/sys", NEWROOT "/sys");

	if (chdir(NEWROOT))
		fail("chdir " NEWROOT);
	if (mount(".", "/", NULL, MS_MOVE, NULL))
		fail("move " NEWROOT " to /");
	if (chroot("."))
		fail("chroot");
	if (chdir("/"))
		fail("chdir /");
	note("switching to /sbin/init");
	char *const argv[] = {"/sbin/init", NULL};
	execv(argv[0], argv);
	fail("exec /sbin/init");
	return 1;
}
