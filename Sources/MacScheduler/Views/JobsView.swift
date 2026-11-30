import SwiftUI

struct JobsView: View {
    @Environment(AppStore.self) private var store
    let section: AppSection

    var body: some View {
        @Bindable var store = store
        let list = store.jobs(for: section)
        HSplitView {
            VStack(spacing: 0) {
                if section == .system {
                    HStack {
                        Text("其他軟體和 macOS 安裝的背景服務。一般不需要動它們。")
                            .font(.callout).foregroundStyle(.secondary)
                        Spacer()
                        Toggle("包含 Apple 內建", isOn: $store.showApple).toggleStyle(.checkbox)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    Divider()
                }
                if list.isEmpty && store.search.isEmpty && section == .mine && !store.loading {
                    ContentUnavailableView {
                        Label("還沒有排程", systemImage: "clock.badge.plus")
                    } description: {
                        Text("建立一個排程，讓腳本在指定時間自動執行。")
                    } actions: {
                        Button("新增排程") { store.showNewSheet = true }.buttonStyle(.borderedProminent)
                    }
                } else {
                    JobsTable(jobs: list)
                }
            }
            .frame(minWidth: 440, maxWidth: .infinity, maxHeight: .infinity)

            Group {
                if section == .mine, let d = store.newDraft {
                    JobDetailView(newDraft: d).id(store.newDraftID)
                } else if let j = store.selectedJob, list.contains(where: { $0.id == j.id }) {
                    JobDetailView(job: j).id(j.id)
                } else {
                    ContentUnavailableView("選擇一個排程", systemImage: "sidebar.right",
                                           description: Text("從清單選擇排程以檢視或編輯。"))
                }
            }
            .frame(minWidth: 460, idealWidth: 560, maxWidth: .infinity, maxHeight: .infinity)
        }
        .searchable(text: $store.search, placement: .toolbar, prompt: "搜尋")
        .navigationTitle(section == .system ? "系統與第三方" : "我的排程")
        .toolbar {
            ToolbarItemGroup {
                if store.loading { ProgressView().controlSize(.small) }
                Button { Task { await store.refreshAll() } } label: { Label("重新整理", systemImage: "arrow.clockwise") }
                    .help("重新整理（⌘R）")
                if section == .mine {
                    Button { store.showNewSheet = true } label: { Label("新增排程", systemImage: "plus") }
                        .help("新增排程（⌘N）")
                }
            }
        }
        .onChange(of: store.showApple) { _, _ in Task { await store.refreshJobs() } }
        .onChange(of: store.selection) { _, new in if new != nil { store.newDraft = nil } }
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 15_000_000_000)
                if !Task.isCancelled { await store.refreshJobs() }
            }
        }
    }
}

struct JobsTable: View {
    @Environment(AppStore.self) private var store
    let jobs: [Job]

    var body: some View {
        @Bindable var store = store
        Table(jobs, selection: $store.selection) {
            TableColumn("狀態") { j in StatusBadge(status: j.status) }
                .width(min: 64, ideal: 74, max: 90)
            TableColumn("名稱") { j in
                VStack(alignment: .leading, spacing: 1) {
                    Text(displayName(j)).fontWeight(.medium).lineLimit(1)
                    Text(j.programShort).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .width(min: 160, ideal: 240)
            TableColumn("什麼時候") { j in
                Text(j.error != nil ? "設定檔有錯誤" : describeSchedule(j.plist).joined(separator: "、"))
                    .foregroundStyle(j.error != nil ? Color.red : Color.primary)
                    .lineLimit(2)
            }
            .width(min: 120, ideal: 180)
            TableColumn("下次執行") { j in
                if let d = nextRuns(j.plist, 1).first, j.loaded == true, j.disabled != true {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(fmtWhen(d))
                        Text(fmtRel(d)).font(.caption).foregroundStyle(.secondary)
                    }
                } else {
                    Text("—").foregroundStyle(.secondary)
                }
            }
            .width(min: 90, ideal: 110)
        }
        .contextMenu(forSelectionType: Job.ID.self) { ids in
            if let id = ids.first, let job = store.jobs.first(where: { $0.id == id }) {
                JobContextMenu(job: job)
            }
        }
    }

    /// 把 com.xxx.daily-report 顯示成 daily-report，讓清單更好讀
    func displayName(_ j: Job) -> String {
        guard j.scope == .user else { return j.label }
        let parts = j.label.split(separator: ".")
        return parts.count >= 3 ? parts.dropFirst(2).joined(separator: ".") : j.label
    }
}

struct JobContextMenu: View {
    @Environment(AppStore.self) private var store
    let job: Job
    var body: some View {
        if job.error == nil && !job.scope.isApple {
            if job.loaded == true {
                Button("立即執行") { Task { await store.perform(.start, job) } }
                Button("暫停（卸載）") { Task { await store.perform(.unload, job) } }
            } else {
                Button("啟動（載入）") { Task { await store.perform(.load, job) } }
            }
            Divider()
        }
        Button("在 Finder 中顯示") { NSWorkspace.shared.activateFileViewerSelecting([job.path]) }
        Button("複製為新排程") {
            var d = JobDraft(dict: job.plist ?? [:])
            d.label += ".copy"
            store.startNew(d)
        }
    }
}

struct NewJobSheet: View {
    @Environment(AppStore.self) private var store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("新增排程").font(.title2.bold())
            Text("選一個開始的方式，之後都可以修改。").foregroundStyle(.secondary)
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                ForEach(templates(pythons: store.sysInfo.pythons)) { t in
                    Button {
                        store.startNew(t.make())
                        dismiss()
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: t.symbol).font(.title2).frame(width: 32).foregroundStyle(Color.accentColor)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(t.title).fontWeight(.semibold)
                                Text(t.desc).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                        }
                        .padding(12)
                        .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(22)
        .frame(width: 560)
    }
}
