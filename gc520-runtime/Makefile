CC ?= cc
STRIP ?= strip
BUILD ?= build
CPPFLAGS += -Iinclude -Isrc -Iqualified/include -Iqualified/m0/include -isystem qualified/vendor/uapi
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Werror -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Wmissing-prototypes -fPIC -fvisibility=hidden -ffunction-sections -fdata-sections
CORE = src/engine.c src/overlay.c qualified/csc-panel/geometry.c qualified/csc-panel/execute.c qualified/decoded/geometry.c qualified/mxsfb/execute.c qualified/mxsfb/abi.c qualified/native-decoded/owner.c
LINUX = src/drm_nodes.c src/overlay_linux.c qualified/decoded/linux.c qualified/mxsfb/linux.c
.PHONY: all library check product
all: check
$(BUILD):
	mkdir -p $@
library: $(BUILD)/liblumenos-gc520.so.1
$(BUILD)/liblumenos-gc520.so.1: $(CORE) $(LINUX) src/api.c include/lumenos-gc520.h src/engine.h exports.map | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CORE) $(LINUX) src/api.c -shared -Wl,--no-undefined,--gc-sections,-soname,liblumenos-gc520.so.1,--version-script,exports.map $(LDFLAGS) -o $@
# Product/player and fake-only check targets are added below. Never run target ELF.
$(BUILD)/gc520-product-host: $(CORE) tests/host.c tests/native-fakes.h | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(CORE) tests/host.c -Wl,--gc-sections $(LDFLAGS) -o $@
SCANNER ?= wayland-scanner
CPPFLAGS += -I$(BUILD)
$(BUILD)/%-client-protocol.h: protocols/%.xml | $(BUILD)
	$(SCANNER) client-header $< $@
$(BUILD)/%-protocol.c: protocols/%.xml | $(BUILD)
	$(SCANNER) private-code $< $@
$(BUILD)/%-protocol.o: $(BUILD)/%-protocol.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(GST_CFLAGS) $(CFLAGS) -c $< -o $@
HEADERS = $(BUILD)/xdg-shell-client-protocol.h $(BUILD)/linux-dmabuf-client-protocol.h $(BUILD)/presentation-time-client-protocol.h
PROTOCOLS = $(BUILD)/xdg-shell-protocol.o $(BUILD)/linux-dmabuf-protocol.o $(BUILD)/presentation-time-protocol.o
$(BUILD)/player.o: src/player.c src/media.h src/policy.h src/stage.h include/lumenos-gc520.h $(HEADERS) | $(BUILD)
	$(CC) $(CPPFLAGS) $(GST_CFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD)/media.o: src/media.c src/media.h include/lumenos-gc520.h | $(BUILD)
	$(CC) $(CPPFLAGS) $(GST_CFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD)/policy.o: src/policy.c src/policy.h | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD)/stage.o: src/stage.c src/stage.h | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD)/lumenos-gc520-player: $(BUILD)/player.o $(BUILD)/media.o $(BUILD)/policy.o $(BUILD)/stage.o $(PROTOCOLS) $(BUILD)/liblumenos-gc520.so.1
	$(CC) $(CFLAGS) $(BUILD)/player.o $(BUILD)/media.o $(BUILD)/policy.o $(BUILD)/stage.o $(PROTOCOLS) -L$(BUILD) -l:liblumenos-gc520.so.1 $(GST_LIBS) $(LDFLAGS) -Wl,--no-undefined,--gc-sections -o $@
$(BUILD)/lumenos-gc520-play: src/launcher.c | $(BUILD)
	$(CC) $(CFLAGS) $< -static $(LDFLAGS) -Wl,--gc-sections -o $@
product: $(BUILD)/liblumenos-gc520.so.1 $(BUILD)/lumenos-gc520-player $(BUILD)/lumenos-gc520-play
# Compilation only. No product target is ever invoked by make/check/build scripts.
$(BUILD)/gc520-policy-host: src/policy.c src/policy.h tests/policy_host.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) src/policy.c tests/policy_host.c -Wl,--gc-sections,--wrap=open,--wrap=openat,--wrap=close,--wrap=fstat,--wrap=pread,--wrap=read,--wrap=getuid,--wrap=geteuid $(LDFLAGS) -o $@
$(BUILD)/gc520-stage-host: src/stage.c src/stage.h tests/stage_host.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) tests/stage_host.c -Wl,--gc-sections,--wrap=open,--wrap=mmap,--wrap=munmap,--wrap=fstat,--wrap=read $(LDFLAGS) -o $@
$(BUILD)/gc520-overlay-host: src/overlay.c src/overlay.h tests/overlay_host.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) src/overlay.c qualified/csc-panel/geometry.c tests/overlay_host.c -Wl,--gc-sections $(LDFLAGS) -o $@
$(BUILD)/gc520-api-host: src/api.c tests/api_host.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -ffunction-sections -fdata-sections src/api.c tests/api_host.c -Wl,--gc-sections $(LDFLAGS) -o $@
check: $(BUILD)/gc520-api-host $(BUILD)/gc520-product-host $(BUILD)/gc520-policy-host $(BUILD)/gc520-stage-host $(BUILD)/gc520-overlay-host
	python3 tests/check_host.py $(BUILD)/gc520-api-host
	python3 tests/drm_nodes.py
	python3 tests/check_host.py $(BUILD)/gc520-product-host
	python3 tests/check_host.py $(BUILD)/gc520-policy-host
	python3 tests/check_host.py $(BUILD)/gc520-stage-host
	python3 tests/check_host.py $(BUILD)/gc520-overlay-host

# SDK include paths only; all IPC/timing used by this test is mocked.
$(BUILD)/gc520-player-host: tests/player_host.c src/player.c src/stage.c $(HEADERS) | $(BUILD)
	$(CC) $(CPPFLAGS) $(GST_CFLAGS) $(CFLAGS) -Wno-unused-function tests/player_host.c src/stage.c -Wl,--gc-sections,--wrap=gp_stage_retired $(LDFLAGS) -o $@
player-check: $(BUILD)/gc520-player-host
	python3 tests/check_host.py $(BUILD)/gc520-player-host
