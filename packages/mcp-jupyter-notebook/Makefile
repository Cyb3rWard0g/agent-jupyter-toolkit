SHELL=/bin/bash

.DEFAULT_GOAL := default

.PHONY: clean build

VERSION ?= $(patsubst v%,%,$(shell git describe --tags --exact-match --match 'v[0-9]*' 2>/dev/null))
IMAGE ?= ghcr.io/cyb3rward0g/mcp-jupyter-notebook

default: all ## default target is all

help: ## display this help
	@awk 'BEGIN {FS = ":.*##"; printf "\nUsage:\n  make \033[36m<target>\033[0m\n"} /^[a-zA-Z_-]+:.*?##/ { printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2 } /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) } ' $(MAKEFILE_LIST)

all: clean build ## clean and build

install: ## install the package
	pip install .

dev: ## install for development
	pip install -e ".[dev]"

test: ## run the unit tests
	pytest

build: ## build the package
	pip install build
	python -m build .

clean: ## clean build artifacts
	rm -rf dist/ build/ *.egg-info src/*.egg-info

.PHONY: check-version build-docker start-docker pull-docker push-docker
check-version:
	@test -n "$(VERSION)" || { echo "Check out a release tag or pass VERSION to make" >&2; exit 1; }

build-docker: check-version ## build and publish the multi-platform image
	docker buildx build --platform linux/amd64,linux/arm64 --push \
	  --build-arg VERSION="$(VERSION)" -t "$(IMAGE):$(VERSION)" -t "$(IMAGE):latest" .

start-docker: ## start the MCP server using the caller's Jupyter settings
	docker run -i --rm --network=host \
	  -e MCP_JUPYTER_BASE_URL -e MCP_JUPYTER_TOKEN "$(IMAGE):latest"

pull-docker: ## pull the latest docker image
	docker image pull "$(IMAGE):latest"

push-docker: check-version ## push the docker image to the registry
	docker push "$(IMAGE):$(VERSION)"
	docker push "$(IMAGE):latest"

publish-pypi: ## publish the pypi package
	rm -rf dist/ && python -m build
	@exec echo
	@exec echo twine upload ./dist/*-py3-none-any.whl
	@exec echo
	@exec echo https://pypi.org/project/mcp-jupyter-notebook/#history
