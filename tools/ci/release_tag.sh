#!/usr/bin/env bash
# Check or publish one release tag against the exact workflow commit.
set -euo pipefail

case "${1:-}" in
    check|publish) ;;
    *) echo "Usage: $0 check|publish" >&2; exit 2 ;;
esac

tag_ref="refs/tags/$RELEASE_TAG"
git check-ref-format "$tag_ref"
if [[ $(git rev-parse --verify HEAD) != "$GITHUB_SHA" ]]; then
    echo "ERROR: checkout does not match workflow commit $GITHUB_SHA" >&2
    exit 1
fi

remote_tag_target() {
    # Annotated tags advertise both the tag object and its peeled target.
    git ls-remote --tags origin "$tag_ref" "$tag_ref^{}" |
        awk -v ref="$tag_ref" '
            $2 == ref { direct = $1 }
            $2 == ref "^{}" { peeled = $1 }
            END { print (peeled ? peeled : direct) }
        '
}

remote_target=$(remote_tag_target)
if [[ -n "$remote_target" && "$remote_target" != "$GITHUB_SHA" ]]; then
    echo "ERROR: $tag_ref already points to $remote_target, not $GITHUB_SHA" >&2
    exit 1
fi

if [[ "$1" == publish && -z "$remote_target" ]]; then
    # A non-forced push cannot replace an existing tag. A concurrent push
    # or a lost response can be accepted only if the remote now agrees.
    if ! git push --no-follow-tags origin "$GITHUB_SHA:$tag_ref"; then
        echo "Tag push failed; checking the remote ref." >&2
    fi
    remote_target=$(remote_tag_target)
    if [[ "$remote_target" != "$GITHUB_SHA" ]]; then
        echo "ERROR: $tag_ref was not published at $GITHUB_SHA (remote target: ${remote_target:-absent})" >&2
        exit 1
    fi
fi
