package tech.kylinlab.kylin.ocr.sample

import android.app.Activity
import android.graphics.Typeface
import android.os.Bundle
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.File

/**
 * Minimal E2E host: one button, one scrollable results view, one summary line.
 * No Compose and no third-party UI dependencies.
 */
class MainActivity : Activity() {

    private lateinit var statusView: TextView
    private lateinit var resultsView: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }

        val runButton = Button(this).apply { text = "Run E2E" }

        statusView = TextView(this).apply { text = "idle" }

        resultsView = TextView(this).apply {
            typeface = Typeface.MONOSPACE
            setTextIsSelectable(true)
            textSize = 11f
        }

        val scroll = ScrollView(this).apply { addView(resultsView) }

        root.addView(runButton)
        root.addView(statusView, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        root.addView(scroll, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))

        setContentView(root)

        runButton.setOnClickListener { runE2E(runButton) }
    }

    private fun runE2E(runButton: Button) {
        runButton.isEnabled = false
        statusView.text = "running 13 cases…"
        resultsView.text = ""

        Thread {
            val context = applicationContext
            val prepared = E2EAssets.ensureExtracted(context)
            val runner = E2ERunner(
                context,
                if (prepared) File(context.filesDir, "models") else null,
                if (prepared) File(context.filesDir, "fixtures") else null,
            )
            val report = try {
                runner.runAll()
            } catch (error: Throwable) {
                null
            }

            val lines = if (report == null) {
                "runner crashed before producing a report"
            } else {
                report.cases.joinToString("\n") { case ->
                    val suffix = if (case.error.isEmpty()) "" else " — ${case.error}"
                    "${case.id} ${case.name}: ${case.status}$suffix"
                }
            }
            val output = try {
                if (report == null) null else runner.writeReport(report)
            } catch (error: Throwable) {
                null
            }

            runOnUiThread {
                statusView.text = if (report == null) {
                    "failed: runner crashed"
                } else {
                    "passed ${report.passed}/${report.cases.size} · failed ${report.failed} · " +
                        (output?.absolutePath ?: "report not written")
                }
                resultsView.text = lines
                runButton.isEnabled = true
            }
        }.start()
    }
}
