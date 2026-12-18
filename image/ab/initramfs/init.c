/*
 * LumenOS A/B initramfs /init (layout ab-1). Static, no shell.
 *
 *  1. mount /proc /sys /dev
 *  2. read lumenos.slot=a|b (required) and lumenos.datalabel= (default "userdata")
 *     from the kernel command line
 *  3. wait for exactly one block device whose PARTNAME is the data label, mount it
 *     (ext4, rw) at /userdata
 *  4. attach /userdata/slots/<slot>/root.img to a loop device read-only and mount it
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
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/loop.h>
#include <stdarg.h>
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

/* /dev/<name> of the single block device whose uevent has PARTNAME=<label>. */
static int find_partition(const char *label, char *out, size_t outlen)
{
	DIR *d = opendir("/sys/class/block");
	int found = 0;
	struct dirent *e;
	if (!d)
		return -1;
	while ((e = readdir(d))) {
		char path[300], buf[1024], devname[128] = "";
		int named = 0;
		if (e->d_name[0] == '.')
			continue;
		snprintf(path, sizeof path, "/sys/class/block/%s/uevent", e->d_name);
		FILE *f = fopen(path, "r");
		if (!f)
			continue;
		while (fgets(buf, sizeof buf, f)) {
			buf[strcspn(buf, "\n")] = 0;
			if (!strncmp(buf, "DEVNAME=", 8)) {
				if (strlen(buf + 8) >= sizeof devname)
					continue;          /* never truncate a device name */
				memcpy(devname, buf + 8, strlen(buf + 8) + 1);
			} else if (!strncmp(buf, "PARTNAME=", 9)) {
				named = !strcmp(buf + 9, label);   /* compared whole, never copied */
			}
		}
		fclose(f);
		if (devname[0] && named) {
			found++;
			snprintf(out, outlen, "/dev/%s", devname);
		}
	}
	closedir(d);
	return found;
}

static void loop_mount_root(const char *image)
{
	int ctl = open("/dev/loop-control", O_RDWR | O_CLOEXEC);
	if (ctl < 0)
		fail("open /dev/loop-control");
	int n = ioctl(ctl, LOOP_CTL_GET_FREE);
	if (n < 0)
		fail("LOOP_CTL_GET_FREE");
	close(ctl);
	char dev[32];
	snprintf(dev, sizeof dev, "/dev/loop%d", n);
	int backing = open(image, O_RDONLY | O_CLOEXEC);
	if (backing < 0)
		fail("open %s", image);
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
	snprintf(lower, sizeof lower, NEWROOT "/%s", name);
	if (!is_dir(lower)) {
		if (strncmp(name, "var/", 4)) {
			note("no /%s in this root; not overlaid", name);
			return;
		}
		mkdirs(lower, 0755);   /* inside the writable per-slot /var */
	}
	snprintf(upper, sizeof upper, "%s/upper", layer);
	snprintf(work, sizeof work, "%s/work", layer);
	mkdirs(upper, 0755);
	mkdirs(work, 0700);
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
	char *label = cmdline_value(cmdline, "lumenos.datalabel");
	if (!slot || (strcmp(slot, "a") && strcmp(slot, "b")))
		fail("lumenos.slot=a|b missing from the kernel command line");
	if (!label)
		label = "userdata";
	note("slot %s, data partition label %s", slot, label);

	char dev[160];
	int found = 0;
	for (int i = 0; i < 100 && found == 0; i++) {   /* like rootwait: up to 10 s */
		found = find_partition(label, dev, sizeof dev);
		if (found == 0)
			usleep(100000);
	}
	if (found != 1)
		fail("%d partitions named %s (need exactly one)", found, label);

	mkdirs(USERDATA, 0755);
	if (mount(dev, USERDATA, "ext4", MS_NOATIME | MS_NODEV, NULL))
		fail("mount %s (ext4) at " USERDATA, dev);

	char image[256];
	snprintf(image, sizeof image, USERDATA "/slots/%s/root.img", slot);
	mkdirs(NEWROOT, 0755);
	loop_mount_root(image);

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
