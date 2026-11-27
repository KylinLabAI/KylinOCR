#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"

# The facade symbols are compile-time linked (wrappers/swift Package.swift
# linkerSettings). SwiftPM has no search path for the staged core libs, so
# propagate the harness --lib-dir into -L/-rpath link flags.
lib_dir=""
prev_arg=""
for arg in "$@"; do
    if [ "$prev_arg" = "--lib-dir" ]; then
        lib_dir=$arg
    fi
    prev_arg=$arg
done

link_flags=""
if [ -n "$lib_dir" ]; then
    # Each -Xswiftc passes ONE token to swiftc; each -Xlinker consumes ONE
    # token, so -rpath needs its directory wrapped in -Xlinker too.
    link_flags="-Xswiftc -Xlinker -Xswiftc -L$lib_dir -Xswiftc -Xlinker -Xswiftc -rpath -Xswiftc -Xlinker -Xswiftc $lib_dir"
fi

exec swift run -c release $link_flags SampleMacSwiftTest "$@"
