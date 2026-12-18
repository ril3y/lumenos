/* Test-only /sbin/init for the A/B initramfs QEMU test: reports what the booted system
 * looks like, then powers off. Each line starts with "PROBE ". */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

static void cat_line(const char *label, const char *path)
{
	char buf[256] = "";
	FILE *f = fopen(path, "r");
	if (f) {
		if (!fgets(buf, sizeof buf, f))
			buf[0] = 0;
		fclose(f);
		buf[strcspn(buf, "\n")] = 0;
		printf("PROBE %s=%s\n", label, buf);
	} else {
		printf("PROBE %s=<missing>\n", label);
	}
}

static void try_write(const char *label, const char *path, const char *text)
{
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (fd < 0) {
		printf("PROBE %s=denied errno=%d\n", label, errno);
		return;
	}
	if (write(fd, text, strlen(text)) < 0 || fsync(fd))
		printf("PROBE %s=error errno=%d\n", label, errno);
	else
		printf("PROBE %s=ok\n", label);
	close(fd);
}

int main(void)
{
	char line[512];
	printf("PROBE begin pid=%d\n", getpid());
	cat_line("slot-id", "/slot-id");
	cat_line("etc-marker-before", "/etc/ab-test-marker");
	cat_line("unit-firmware", "/usr/lib/firmware/lumenos-unit-test.txt");
	try_write("etc-write", "/etc/ab-test-marker", "written-by-slot-");
	{
		char id[8] = "?";
		FILE *f = fopen("/slot-id", "r");
		if (f) { if (!fgets(id, sizeof id, f)) id[0] = '?'; fclose(f); }
		id[strcspn(id, "\n")] = 0;
		int fd = open("/etc/ab-test-marker", O_WRONLY | O_APPEND);
		if (fd >= 0) { if (write(fd, id, strlen(id)) < 0) {} fsync(fd); close(fd); }
	}
	try_write("usr-write", "/usr/ab-test-should-fail", "x");
	try_write("var-write", "/var/ab-test", "x");
	cat_line("var-slot-before", "/var/lib/ab-slot-file");
	try_write("var-slot-write", "/var/lib/ab-slot-file", "slot-local");
	cat_line("varlog-before", "/var/log/ab-shared");
	try_write("varlog-write", "/var/log/ab-shared", "shared");
	cat_line("nm-before", "/var/lib/NetworkManager/ab-shared");
	try_write("nm-write", "/var/lib/NetworkManager/ab-shared", "wifi");
	struct stat st;
	printf("PROBE userdata-mounted=%s\n", stat("/lumenos/userdata/slots", &st) == 0 ? "yes" : "no");
	FILE *m = fopen("/proc/mounts", "r");
	while (m && fgets(line, sizeof line, m)) {
		line[strcspn(line, "\n")] = 0;
		printf("PROBE mount %s\n", line);
	}
	if (m)
		fclose(m);
	cat_line("cmdline", "/proc/cmdline");
	printf("PROBE end\n");
	fflush(stdout);
	sync();
	reboot(RB_POWER_OFF);
	return 0;
}
