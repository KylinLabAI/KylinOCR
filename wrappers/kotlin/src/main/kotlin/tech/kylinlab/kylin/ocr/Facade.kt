package tech.kylinlab.kylin.ocr

/** Thin Kotlin binding over the core generic OCR facade (TODO-021). */
data class Descriptor(
    val id: String,
    val type: String,
    val available: Boolean,
    val skipReason: String,
)

class FacadeEngine internal constructor(private val handle: Long) : AutoCloseable {
    /** Returns one UTF-8 string per recognized block, exactly as the core wrote it. */
    fun recognize(rgb: ByteArray, width: Int, height: Int, maxBlocks: Int = 256): List<String> {
        require(rgb.size >= width * height * 3) { "RGB buffer is smaller than width*height*3" }
        return KylinNative.facadeRecognize(handle, rgb, width, height, maxBlocks).toList()
    }

    override fun close() {
        KylinNative.facadeDestroy(handle)
    }
}

object Facade {
    fun catalog(): List<Descriptor> = KylinNative.facadeCatalog().map { row ->
        val parts = row.split('\u001f', limit = 4)
        Descriptor(parts[0], parts[1], parts[2] == "1", parts.getOrNull(3).orEmpty())
    }

    fun find(id: String): Descriptor? = catalog().firstOrNull { it.id == id }

    fun create(type: String, implementationId: String): FacadeEngine {
        val handle = KylinNative.facadeCreate(type, implementationId)
        if (handle == 0L) throw KylinOcrException(KylinNative.facadeLastError())
        return FacadeEngine(handle)
    }
}
