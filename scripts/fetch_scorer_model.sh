#!/usr/bin/env sh
# Download the fine-tuned scorer (GGUF) from a GitHub release into models/scorer/.
# Usage: scripts/fetch_scorer_model.sh <release-tag>   (needs gh, authenticated)
set -eu
TAG="${1:?release tag, e.g. scorer-v1}"
mkdir -p models/scorer
gh release download "$TAG" --pattern 'scorer-lora.Q4_K_M.gguf' --dir models/scorer --clobber
ls -lh models/scorer
