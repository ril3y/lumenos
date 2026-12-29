.PHONY: image kernel check reproducibility dev-release
PROFILE ?= mirror-cma256
image:
	bash scripts/build-in-container.sh image --profile "$(PROFILE)"
kernel:
	bash scripts/build-in-container.sh kernel --profile "$(PROFILE)"
check:
	bash scripts/build-system.sh --mode checks
reproducibility:
	bash scripts/build-in-container.sh reproducibility --profile "$(PROFILE)"
# Developer channel (host only): make dev-release COMPONENT=ui UI_SOURCE=../lumenos-ui \
#   VERSION=0.7.0-dev.20261228.1 REVISION=1 SERVER=https://HOST:8443/ DEST=DIR KEY=DEV_KEY
COMPONENT ?= ui
dev-release:
	@test "$(COMPONENT)" = ui || { echo "dev-release: only COMPONENT=ui exists in phase 1" >&2; exit 2; }
	python3 -I scripts/dev/dev-release.py ui --ui-source "$(UI_SOURCE)" --version "$(VERSION)" \
	  --revision "$(REVISION)" --server "$(SERVER)" --dest "$(DEST)" --key "$(KEY)" $(DEV_RELEASE_ARGS)
