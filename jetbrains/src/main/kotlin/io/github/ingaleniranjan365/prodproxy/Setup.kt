package io.github.ingaleniranjan365.prodproxy

import com.google.gson.GsonBuilder
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.intellij.ide.BrowserUtil
import com.intellij.notification.Notification
import com.intellij.notification.NotificationAction
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.actionSystem.AnAction
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.ide.CopyPasteManager
import com.intellij.openapi.options.ShowSettingsUtil
import com.intellij.openapi.project.Project
import com.intellij.openapi.startup.ProjectActivity
import com.intellij.openapi.vfs.LocalFileSystem
import java.awt.datatransfer.StringSelection
import java.io.File
import java.nio.file.Files
import java.nio.file.Path

/** The command every MCP client runs: `uvx prodproxy mcp`, with uvx found even when the IDE was started from the Dock. */
object Prodproxy {
    const val PACKAGE = "prodproxy"
    const val UV_INSTALL = "https://docs.astral.sh/uv/getting-started/installation/"
    const val HOME = "https://ingaleniranjan365.github.io/prodproxy/"

    /** uvx on PATH or in the places uv's installers put it; GUI apps on macOS don't see the shell's PATH. */
    fun findUvx(): String? {
        val home = System.getProperty("user.home")
        val names = if (System.getProperty("os.name").lowercase().contains("win")) listOf("uvx.exe") else listOf("uvx")
        val dirs = (System.getenv("PATH") ?: "").split(File.pathSeparator) +
            listOf("$home/.local/bin", "$home/.cargo/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
                "$home\\AppData\\Local\\uv\\bin", "$home\\.local\\bin")
        for (d in dirs) for (n in names) {
            val f = File(d, n)
            if (f.isFile && f.canExecute()) return f.absolutePath
        }
        return null
    }

    fun serverEntry(uvx: String, project: Project): JsonObject = JsonObject().apply {
        addProperty("command", uvx)
        add("args", com.google.gson.JsonArray().apply { add(PACKAGE); add("mcp") })
        project.basePath?.let { add("env", JsonObject().apply { addProperty("PRODPROXY_PROJECT_DIR", it) }) }
    }

    /** Adds or replaces the "prodproxy" server in an mcp.json-style file, keeping every other server and key. */
    fun mergeInto(file: Path, entry: JsonObject): Boolean {
        val root: JsonObject = if (Files.exists(file)) {
            runCatching { JsonParser.parseString(Files.readString(file)).asJsonObject }.getOrNull() ?: return false
        } else JsonObject()
        val servers = root.getAsJsonObject("mcpServers") ?: JsonObject().also { root.add("mcpServers", it) }
        servers.add("prodproxy", entry)
        Files.createDirectories(file.parent)
        Files.writeString(file, GsonBuilder().setPrettyPrinting().create().toJson(root) + "\n")
        LocalFileSystem.getInstance().refreshAndFindFileByNioFile(file)
        return true
    }

    fun configured(project: Project): Boolean {
        val base = project.basePath ?: return false
        return listOf(".mcp.json", ".junie/mcp/mcp.json").any { rel ->
            val f = Path.of(base, rel)
            Files.exists(f) && runCatching { Files.readString(f).contains("\"prodproxy\"") }.getOrDefault(false)
        }
    }

    fun notify(project: Project?, title: String, text: String, type: NotificationType, vararg actions: NotificationAction) {
        val n: Notification = NotificationGroupManager.getInstance().getNotificationGroup("prodproxy")
            .createNotification(title, text, type)
        actions.forEach { n.addAction(it) }
        n.notify(project)
    }

    /** Writes prodproxy into the project's Claude Code and Junie MCP files, and readies AI Assistant's setting. */
    fun setUp(project: Project) {
        val uvx = findUvx()
        if (uvx == null) {
            notify(project, "prodproxy needs uv",
                "prodproxy runs with uv, which isn't installed (or isn't where the IDE can find it). Install it, then run Tools | Set Up prodproxy again.",
                NotificationType.WARNING,
                NotificationAction.createSimple("Install uv") { BrowserUtil.browse(UV_INSTALL) })
            return
        }
        val base = project.basePath ?: return
        val entry = serverEntry(uvx, project)
        val written = mutableListOf<String>()
        val failed = mutableListOf<String>()
        for ((rel, who) in listOf(".mcp.json" to "Claude Code", ".junie/mcp/mcp.json" to "Junie")) {
            if (mergeInto(Path.of(base, rel), entry)) written += "$who ($rel)" else failed += rel
        }
        val snippet = GsonBuilder().setPrettyPrinting().create().toJson(JsonObject().apply {
            add("mcpServers", JsonObject().apply { add("prodproxy", entry) })
        })
        CopyPasteManager.getInstance().setContents(StringSelection(snippet))
        val text = buildString {
            append("Added for ").append(written.joinToString(" and ")).append(". ")
            if (failed.isNotEmpty()) append("Couldn't read ").append(failed.joinToString()).append(" as JSON, so it was left alone. ")
            append("For AI Assistant, the server's JSON is on your clipboard: paste it in its Model Context Protocol settings.")
        }
        notify(project, "prodproxy is set up", text, NotificationType.INFORMATION,
            NotificationAction.createSimple("Open AI Assistant MCP settings") {
                ShowSettingsUtil.getInstance().showSettingsDialog(project, "Model Context Protocol")
            },
            NotificationAction.createSimple("How to use it") { BrowserUtil.browse(HOME) })
    }
}

class SetUpAction : AnAction() {
    override fun actionPerformed(e: AnActionEvent) {
        e.project?.let { Prodproxy.setUp(it) }
    }

    override fun update(e: AnActionEvent) {
        e.presentation.isEnabled = e.project?.basePath != null
    }

    override fun getActionUpdateThread() = com.intellij.openapi.actionSystem.ActionUpdateThread.BGT
}

/** Once per project: offers setup if prodproxy isn't in the project's MCP files yet. Never writes anything by itself. */
class OfferSetup : ProjectActivity {
    override suspend fun execute(project: Project) {
        val key = "prodproxy.offered"
        val props = com.intellij.ide.util.PropertiesComponent.getInstance(project)
        if (props.getBoolean(key) || Prodproxy.configured(project)) return
        props.setValue(key, true)
        Prodproxy.notify(project, "prodproxy",
            "Give your coding agent production's observability: add prodproxy's MCP server to this project for Claude Code, Junie and AI Assistant.",
            NotificationType.INFORMATION,
            NotificationAction.createSimpleExpiring("Set up prodproxy") { Prodproxy.setUp(project) })
    }
}
