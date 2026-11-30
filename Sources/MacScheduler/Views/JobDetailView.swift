import AppKit
import Combine
import SwiftUI

enum DetailTab: String, CaseIterable, Identifiable {
    case overview = "概覽", edit = "編輯", logs = "日誌"
    var id: String { rawValue }
}

struct JobDetailView: View {
    @Environment(AppStore.self) private var store
    let job: Job?
    let scope: Scope
    @StateVar private var draft: JobDraft
    @StateVar private var tab: DetailTab
    @StateVar private var reloadAfterSave = true
    @StateVar private var saving = false
    @StateVar private var pendingDict: [String: Any]?
    @StateVar private var pendingErrors: [LintItem] = []

    init(job: Job) {
        self.job = job
        self.scope = job.scope
        _draft = StateVar(initialValue: JobDraft(dict: job.plist ?? [:]))
        _tab = StateVar(initialValue: .overview)
    }

    init(newDraft: JobDraft) {
        self.job = nil
        self.scope = .user
        _draft = StateVar(initialValue: newDraft)
        _tab = StateVar(initialValue: .edit)
    }

    var isNew: Bool { job == nil }
    var readOnly: Bool { scope.isApple }

    var tabs: [DetailTab] {
        if isNew { return [.edit] }
        if job?.error != nil { return [.overview] }
        return DetailTab.allCases
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            if tabs.count > 1 {
                Picker("", selection: $tab) {
                    ForEach(tabs) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(maxWidth: 320)
                .padding(.bottom, 10)
            }
            Divider()
            Group {
                switch tab {
                case .overview:
                    if let job { OverviewTab(job: job, onEdit: { tab = .edit }, onLogs: { tab = .logs }) }
                case .edit:
                    EditorTab(draft: $draft, scope: scope, path: job?.path, readOnly: readOnly)
                case .logs:
                    if let job { LogsTab(job: job) }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            if tab == .edit && !readOnly {
                Divider()
                saveBar
            }
        }
        .alert("設定有錯誤", isPresented: Binding(get: { pendingDict != nil }, set: { if !$0 { pendingDict = nil } })) {
            Button("取消", role: .cancel) { pendingDict = nil }
            Button("仍要儲存") {
                if let d = pendingDict { Task { await doSave(d) } }
                pendingDict = nil
            }
        } message: {
            Text(pendingErrors.map { "• " + $0.msg }.joined(separator: "\n"))
        }
    }

    var header: some View {
        HStack(spacing: 10) {
            if let job { StatusBadge(status: job.status) }
            Text(isNew ? (draft.label.isEmpty ? "新排程" : draft.label) : job!.label)
                .font(.title3.weight(.semibold))
                .lineLimit(1)
                .truncationMode(.middle)
                .textSelection(.enabled)
            Spacer()
            if isNew {
                Button { store.newDraft = nil } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                    .buttonStyle(.borderless)
                    .help("取消新增")
            }
        }
        .padding(16)
    }

    var saveBar: some View {
        HStack(spacing: 12) {
            if isNew { Button("取消") { store.newDraft = nil } }
            Spacer()
            if saving { ProgressView().controlSize(.small) }
            Toggle(isNew ? "建立後立即啟動" : "儲存後套用", isOn: $reloadAfterSave)
                .help("勾選時會自動（重新）載入，讓新設定立即生效")
            Button {
                Task { await save() }
            } label: {
                Text(isNew ? "建立排程" : "儲存").frame(minWidth: 70)
            }
            .buttonStyle(.borderedProminent)
            .keyboardShortcut("s")
            .disabled(saving)
        }
        .padding(12)
    }

    func save() async {
        let dict = draft.toDict()
        let errs = Launchd.lint(dict, scope: scope, path: job?.path).filter { $0.level == .error }
        if !errs.isEmpty {
            pendingErrors = errs
            pendingDict = dict
            return
        }
        await doSave(dict)
    }

    func doSave(_ dict: [String: Any]) async {
        saving = true
        _ = await store.save(dict: dict, original: job, scope: scope, reload: reloadAfterSave)
        saving = false
    }
}

// MARK: - 概覽

struct OverviewTab: View {
    @Environment(AppStore.self) private var store
    let job: Job
    var onEdit: () -> Void
    var onLogs: () -> Void
    @StateVar private var confirmDelete = false
    @StateVar private var showXML = false
    @StateVar private var printText: String?

    var body: some View {
        let p = job.plist ?? [:]
        let problems = job.plist == nil ? [] : Launchd.lint(p, scope: job.scope, path: job.path).filter { $0.level != .info }
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let e = job.error {
                    VStack(alignment: .leading, spacing: 8) {
                        Label("設定檔格式錯誤", systemImage: "xmark.octagon.fill").foregroundStyle(.red).font(.headline)
                        Text(e).font(.callout).textSelection(.enabled)
                        Button("用 XML 修正…") { showXML = true }
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                }
                if job.scope.isApple {
                    note("這是 macOS 內建項目，只能檢視。")
                } else if job.scope != .user {
                    note("這是其他軟體安裝的背景服務，修改或卸載可能影響該軟體。")
                }
                if job.disabled == true {
                    note("這個排程已被停用，按「啟用」才會執行。")
                }

                if job.error == nil { actions }

                VStack(alignment: .leading, spacing: 12) {
                    info("什麼時候") { Text(describeSchedule(p).joined(separator: "、")) }
                    let ns = nextRuns(p, 3)
                    if !ns.isEmpty && job.loaded == true && job.disabled != true {
                        info("接下來") {
                            VStack(alignment: .leading, spacing: 2) {
                                ForEach(ns, id: \.self) { d in
                                    Text(fmtWhen(d)) + Text("　" + fmtRel(d)).foregroundColor(.secondary)
                                }
                            }
                        }
                    }
                    info("上次結果") { lastResult }
                    info("執行") {
                        Text(job.programFull.isEmpty ? "—" : job.programFull)
                            .font(.system(.callout, design: .monospaced))
                            .textSelection(.enabled)
                    }
                    if job.str("StandardOutPath") != nil || job.str("StandardErrorPath") != nil {
                        info("日誌") { Button("查看日誌") { onLogs() }.buttonStyle(.link) }
                    }
                }

                if !problems.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("需要注意").font(.headline)
                        LintList(items: problems)
                    }
                }

                DisclosureGroup("技術細節") {
                    VStack(alignment: .leading, spacing: 8) {
                        detail("Label", job.label)
                        detail("檔案", job.path.path)
                        detail("修改時間", fmtDate(job.mtime))
                        if let pid = job.pid { detail("PID", String(pid)) }
                        HStack {
                            Button("在 Finder 顯示") { NSWorkspace.shared.activateFileViewerSelecting([job.path]) }
                            Button("檢視 XML") { showXML = true }
                            Button(printText == nil ? "載入 launchctl 狀態" : "重新整理狀態") { loadPrint() }
                        }
                        .controlSize(.small)
                        if let printText {
                            Text(printText)
                                .font(.system(.caption, design: .monospaced))
                                .textSelection(.enabled)
                                .padding(8)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
                        }
                    }
                    .padding(.top, 8)
                }
                .foregroundStyle(.secondary)
            }
            .padding(18)
        }
        .confirmationDialog("刪除「\(job.label)」？", isPresented: $confirmDelete) {
            Button("刪除", role: .destructive) { Task { await store.perform(.delete, job) } }
        } message: {
            Text("會先停止排程，檔案移到 ~/.mac_scheduler_backups/deleted，需要時可以復原。")
        }
        .sheet(isPresented: $showXML) {
            XMLSheet(initial: (try? String(contentsOf: job.path, encoding: .utf8)) ?? plistXML(p),
                     readOnly: job.scope.isApple) { d in
                Task { await store.save(dict: d, original: job, scope: job.scope, reload: job.loaded == true) }
            }
        }
    }

    @ViewBuilder
    var lastResult: some View {
        if job.pid != nil {
            Label("正在執行", systemImage: "circle.fill").foregroundStyle(.green)
        } else if let c = job.lastExit {
            if c == 0 {
                Label("成功", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    Label("失敗（結束碼 \(c)）", systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    if let t = EXIT_TEXT[c] { Text(t).font(.caption).foregroundStyle(.secondary) }
                }
            }
        } else {
            Text(job.loaded == true ? "還沒執行過" : "—").foregroundStyle(.secondary)
        }
    }

    var actions: some View {
        HStack(spacing: 8) {
            if !job.scope.isApple {
                if job.disabled == true {
                    Button { run(.enable) } label: { Label("啟用", systemImage: "checkmark.circle") }
                        .buttonStyle(.borderedProminent)
                } else if job.loaded == true {
                    Button { run(.start) } label: { Label("立即執行", systemImage: "play.fill") }
                        .buttonStyle(.borderedProminent)
                    Button { run(.unload) } label: { Label("暫停", systemImage: "pause.fill") }
                        .help("卸載排程，之後不會自動執行，直到按「啟動」")
                } else {
                    Button { run(.load) } label: { Label("啟動", systemImage: "play.circle") }
                        .buttonStyle(.borderedProminent)
                        .help("載入排程，讓它依設定的時間自動執行")
                }
            }
            if job.scope == .user || job.scope.writable {
                Button { onEdit() } label: { Label("編輯", systemImage: "pencil") }
            }
            Menu {
                if !job.scope.isApple {
                    if job.loaded == true {
                        Button("重新載入設定") { run(.reload) }
                        Button("強制重新啟動") { run(.restart) }
                        if job.pid != nil { Button("停止執行中的程式") { run(.stop) } }
                    }
                    if job.disabled != true { Button("停用") { run(.disable) } }
                    Divider()
                }
                Button("複製為新排程") {
                    var d = JobDraft(dict: job.plist ?? [:])
                    d.label += ".copy"
                    store.startNew(d)
                }
                Button("在 Finder 顯示") { NSWorkspace.shared.activateFileViewerSelecting([job.path]) }
                if !job.scope.isApple {
                    Divider()
                    Button("刪除…", role: .destructive) { confirmDelete = true }
                }
            } label: {
                Label("更多", systemImage: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            Spacer()
        }
    }

    func run(_ a: JobAction) { Task { await store.perform(a, job) } }

    func info<V: View>(_ title: String, @ViewBuilder _ v: () -> V) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 14) {
            Text(title).foregroundStyle(.secondary).frame(width: 64, alignment: .trailing)
            v().frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    func detail(_ k: String, _ v: String) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(k).frame(width: 64, alignment: .trailing)
            Text(v).font(.system(.callout, design: .monospaced)).foregroundStyle(.primary).textSelection(.enabled)
        }
    }

    func note(_ s: String) -> some View {
        Text(s)
            .font(.callout)
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
    }

    func loadPrint() {
        let j = job
        Task {
            let r = await Task.detached { Launchd.printJob(j) }.value
            printText = r.ok ? r.text : "此服務目前沒有載入。"
        }
    }
}

// MARK: - XML 編輯視窗

struct XMLSheet: View {
    @Environment(\.dismiss) private var dismiss
    let initial: String
    let readOnly: Bool
    var onApply: ([String: Any]) -> Void
    @StateVar private var xml = ""
    @StateVar private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("XML 原始內容").font(.title3.bold())
            TextEditor(text: $xml)
                .font(.system(.body, design: .monospaced))
                .scrollContentBackground(.hidden)
                .padding(6)
                .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
                .disabled(readOnly)
            if let error { Text(error).foregroundStyle(.red).font(.callout) }
            HStack {
                Button("複製") { copyToPasteboard(xml) }
                Spacer()
                Button(readOnly ? "關閉" : "取消") { dismiss() }.keyboardShortcut(.cancelAction)
                if !readOnly {
                    Button("儲存") {
                        switch parseXML(xml) {
                        case .success(let d):
                            onApply(d)
                            dismiss()
                        case .failure(let e):
                            error = "格式錯誤：\(e.localizedDescription)"
                        }
                    }
                    .keyboardShortcut(.defaultAction)
                }
            }
        }
        .padding(20)
        .frame(width: 640, height: 520)
        .onAppear { xml = initial }
    }
}

// MARK: - 日誌

struct LogsTab: View {
    let job: Job
    @StateVar private var source = 0
    @StateVar private var text: AttributedString = AttributedString("讀取中…")
    @StateVar private var meta = ""
    @StateVar private var auto = true
    private let timer = Timer.publish(every: 3, on: .main, in: .common).autoconnect()

    var sources: [(String, String)] {
        var s: [(String, String)] = []
        if let o = job.str("StandardOutPath") { s.append(("輸出", o)) }
        if let e = job.str("StandardErrorPath"), e != job.str("StandardOutPath") { s.append(("錯誤", e)) }
        return s
    }

    var body: some View {
        if sources.isEmpty {
            ContentUnavailableView("沒有設定日誌", systemImage: "doc.text.magnifyingglass",
                                   description: Text("到「編輯」開啟「記錄程式輸出」，就能在這裡看到程式印出的訊息。"))
        } else {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    if sources.count > 1 {
                        Picker("", selection: $source) {
                            ForEach(Array(sources.enumerated()), id: \.offset) { i, s in Text(s.0).tag(i) }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        .frame(width: 140)
                    }
                    Toggle("自動更新", isOn: $auto)
                    Spacer()
                    Button { load() } label: { Image(systemName: "arrow.clockwise") }.help("重新讀取")
                    Button("在「主機」開啟") { openConsole() }
                }
                ScrollViewReader { proxy in
                    ScrollView {
                        Text(text)
                            .font(.system(.callout, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(10)
                        Color.clear.frame(height: 1).id("bottom")
                    }
                    .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
                    .onChange(of: text) { _, _ in proxy.scrollTo("bottom", anchor: .bottom) }
                }
                Text(meta).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            .padding(16)
            .onAppear { load() }
            .onChange(of: source) { _, _ in load() }
            .onReceive(timer) { _ in if auto { load() } }
        }
    }

    func load() {
        guard source < sources.count else { return }
        let path = sources[source].1
        let r = Launchd.tail(path, lines: 500)
        if let e = r.error {
            text = AttributedString(e)
            meta = path
            return
        }
        let raw = r.text ?? ""
        if raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            text = AttributedString("（目前沒有內容）")
        } else {
            var out = AttributedString()
            for (i, line) in raw.components(separatedBy: "\n").enumerated() {
                var a = AttributedString((i > 0 ? "\n" : "") + line)
                if line.range(of: "error|exception|traceback|fail|錯誤|失敗", options: [.regularExpression, .caseInsensitive]) != nil {
                    a.foregroundColor = .red
                }
                out += a
            }
            text = out
        }
        let size = ByteCountFormatter.string(fromByteCount: Int64(r.size), countStyle: .file)
        meta = "\(path) · \(size) · 最後寫入 \(fmtDate(r.mtime))"
    }

    func openConsole() {
        guard source < sources.count else { return }
        let url = URL(fileURLWithPath: sources[source].1)
        let console = URL(fileURLWithPath: "/System/Applications/Utilities/Console.app")
        NSWorkspace.shared.open([url], withApplicationAt: console, configuration: NSWorkspace.OpenConfiguration())
    }
}
