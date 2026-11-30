import AppKit
import SwiftUI

struct ContentView: View {
    @Environment(AppStore.self) private var store

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            List(selection: $store.section) {
                Label {
                    HStack {
                        Text("我的排程")
                        Spacer()
                        if store.failedCount > 0 {
                            Text("\(store.failedCount)")
                                .font(.caption.bold())
                                .padding(.horizontal, 6)
                                .background(Color.orange.opacity(0.25), in: Capsule())
                                .help("有排程上次執行失敗")
                        }
                    }
                } icon: { Image(systemName: "clock") }
                    .tag(AppSection.mine)
                Label("即將執行", systemImage: "calendar").tag(AppSection.upcoming)
                Section("其他") {
                    Label("系統與第三方", systemImage: "gearshape.2").tag(AppSection.system)
                    Label("說明與工具", systemImage: "questionmark.circle").tag(AppSection.help)
                }
            }
            .navigationSplitViewColumnWidth(min: 170, ideal: 190, max: 240)
        } detail: {
            switch store.section ?? .mine {
            case .mine: JobsView(section: .mine)
            case .system: JobsView(section: .system)
            case .upcoming: UpcomingView()
            case .help: HelpView()
            }
        }
        .sheet(isPresented: $store.showNewSheet) { NewJobSheet() }
        .sheet(item: $store.adminRequest) { req in AdminSheet(req: req) }
        .overlay(alignment: .bottomTrailing) { ToastView() }
    }
}

// MARK: - 共用元件

struct StatusBadge: View {
    let status: JobStatus
    var body: some View {
        Text(status.title)
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .foregroundStyle(status.color)
            .background(status.color.opacity(0.15), in: Capsule())
            .fixedSize()
    }
}

struct ExitCodeText: View {
    let code: Int?
    var body: some View {
        if let code {
            Text("\(code)")
                .fontWeight(.semibold)
                .foregroundStyle(code == 0 ? Color.green : Color.red)
                .help(EXIT_TEXT[code] ?? "")
        } else {
            Text("—").foregroundStyle(.secondary)
        }
    }
}

struct LintList: View {
    let items: [LintItem]
    var body: some View {
        if items.isEmpty {
            Label("沒有發現問題", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
        } else {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(items) { w in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: icon(w.level)).foregroundStyle(color(w.level))
                        Text(w.msg).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(color(w.level).opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
                }
            }
        }
    }

    func icon(_ l: LintItem.Level) -> String {
        switch l {
        case .error: return "xmark.octagon.fill"
        case .warn: return "exclamationmark.triangle.fill"
        case .info: return "info.circle.fill"
        }
    }

    func color(_ l: LintItem.Level) -> Color {
        switch l {
        case .error: return .red
        case .warn: return .orange
        case .info: return .secondary
        }
    }
}

struct ToastView: View {
    @Environment(AppStore.self) private var store
    var body: some View {
        if let t = store.toast {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: t.isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                    .foregroundStyle(t.isError ? Color.orange : Color.green)
                Text(t.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                Button { store.toast = nil } label: { Image(systemName: "xmark") }.buttonStyle(.borderless)
            }
            .padding(12)
            .frame(maxWidth: 460, alignment: .leading)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
            .shadow(radius: 8)
            .padding(18)
            .transition(.move(edge: .bottom).combined(with: .opacity))
        }
    }
}

struct AdminSheet: View {
    @Environment(AppStore.self) private var store
    let req: AdminRequest
    @StateVar private var running = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("需要管理員權限", systemImage: "lock.shield").font(.title3.bold())
            Text(req.message)
            Text("將執行下列指令：").font(.callout).foregroundStyle(.secondary)
            ScrollView {
                Text(req.commands.map { "sudo " + $0 }.joined(separator: "\n"))
                    .font(.system(.callout, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10)
            }
            .frame(height: 150)
            .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            HStack {
                Button("複製指令") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(req.commands.map { "sudo " + $0 }.joined(separator: "\n"), forType: .string)
                    store.show("已複製")
                }
                Spacer()
                Button("取消") { store.adminRequest = nil }.keyboardShortcut(.cancelAction)
                Button {
                    running = true
                    Task { await store.runAdmin(req) }
                } label: {
                    if running { ProgressView().controlSize(.small) } else { Text("以管理員身分執行") }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(running)
            }
        }
        .padding(22)
        .frame(width: 580)
    }
}

/// 路徑輸入欄位＋「選擇…」按鈕
struct PathField: View {
    let title: String
    @Binding var text: String
    var prompt = ""
    var directory = false
    var saveFile = false

    var body: some View {
        HStack {
            TextField(title, text: $text, prompt: Text(prompt))
                .font(.system(.body, design: .monospaced))
            Button("選擇…") { pick() }
        }
    }

    func pick() {
        if saveFile {
            let p = NSSavePanel()
            p.canCreateDirectories = true
            if !text.isEmpty {
                p.directoryURL = URL(fileURLWithPath: (text as NSString).deletingLastPathComponent)
                p.nameFieldStringValue = (text as NSString).lastPathComponent
            }
            if p.runModal() == .OK, let u = p.url { text = u.path }
        } else {
            let p = NSOpenPanel()
            p.canChooseFiles = !directory
            p.canChooseDirectories = directory
            p.allowsMultipleSelection = false
            p.showsHiddenFiles = true
            if !text.isEmpty { p.directoryURL = URL(fileURLWithPath: directory ? text : (text as NSString).deletingLastPathComponent) }
            if p.runModal() == .OK, let u = p.url { text = u.path }
        }
    }
}

func copyToPasteboard(_ s: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(s, forType: .string)
}
