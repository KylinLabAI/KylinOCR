package tech.kylinlab.kylin.ocr.sample

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

/**
 * Runs all 13 cases on device and writes the same report as the Activity.
 *
 * The report lands in the app's filesDir, so the test asserts on it directly —
 * no adb pull is required.
 */
@RunWith(AndroidJUnit4::class)
class E2EInstrumentedTest {

    @Test
    fun runsAllCasesAndWritesReport() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext

        assertTrue(
            "models/fixtures are not staged; pass -Pkylin.e2e.models and -Pkylin.e2e.fixtures",
            E2EAssets.ensureExtracted(context),
        )

        val runner = E2ERunner(
            context,
            File(context.filesDir, "models"),
            File(context.filesDir, "fixtures"),
        )
        val report = runner.runAll()

        val failures = report.cases
            .filter { it.status != "pass" }
            .joinToString("; ") { "${it.id} ${it.name}: ${it.error.ifEmpty { it.status }}" }
        assertEquals("failed cases: $failures", 0, report.failed)
        assertEquals(13, report.cases.size)

        val output = runner.writeReport(report)
        assertTrue("report not written: $output", output.isFile && output.length() > 0)
    }
}
