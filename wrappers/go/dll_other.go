//go:build cgo && !windows

package kylinocr

// AddDllDirectory is a no-op outside Windows: the POSIX loader resolves the
// core's dependencies from the normal search path / rpath.
func AddDllDirectory(dir string) error { return nil }
