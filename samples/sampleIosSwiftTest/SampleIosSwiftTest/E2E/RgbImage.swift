import Foundation

/// One E2E fixture image: `int32` little-endian width | `int32` little-endian
/// height | RGB HWC uint8 (`width * height * 3` bytes).
struct RgbImage {
    let width: Int
    let height: Int
    let rgb: [UInt8]

    static func load(from url: URL) throws -> RgbImage {
        let data: Data
        do {
            data = try Data(contentsOf: url)
        } catch {
            throw E2EError.fixtureMissing(url.path)
        }
        guard data.count >= 8 else {
            throw E2EError.fixtureMalformed(url.path)
        }
        let bytes = [UInt8](data)

        func int32LE(at offset: Int) -> Int32 {
            let raw = UInt32(bytes[offset])
                | (UInt32(bytes[offset + 1]) << 8)
                | (UInt32(bytes[offset + 2]) << 16)
                | (UInt32(bytes[offset + 3]) << 24)
            return Int32(bitPattern: raw)
        }

        let width = Int(int32LE(at: 0))
        let height = Int(int32LE(at: 4))
        guard width > 0, height > 0 else {
            throw E2EError.fixtureMalformed(url.path)
        }
        let (pixels, pixelsOverflow) = width.multipliedReportingOverflow(by: height)
        guard !pixelsOverflow else {
            throw E2EError.fixtureMalformed(url.path)
        }
        let (expected, bytesOverflow) = pixels.multipliedReportingOverflow(by: 3)
        guard !bytesOverflow, bytes.count >= 8 + expected else {
            throw E2EError.fixtureTruncated(url.path)
        }
        return RgbImage(width: width, height: height,
                        rgb: Array(bytes[8..<(8 + expected)]))
    }
}
