import AppKit
import SwiftUI

// MARK: - 即將執行

struct UpcomingItem: Identifiable {
    let id = UUID()
    let date: Date
    let job: Job
}

struct UpcomingView: View {
    @Environment(AppStore.self) private var store
    @StateVar private var days = 7
    @StateVar private var includeSystem = false

    var body: some View {
        let items = build()
        let groups = Dictionary(grouping: items) { Calendar.current.startOfDay(for: $0.date) }
        Group {
            if items.isEmpty {
                ContentUnavailableView("接下來沒有定時排程", systemImage: "calendar",
                                       description: Text("只列出已啟動、而且有設定時間的排程。"))
            } else {
                List {
                    ForEach(groups.keys.sorted(), id: \.self) { day in
                        let arr = groups[day]!.sorted { $0.date < $1.date }
                        Section(fmtDay(day)) {
                            ForEach(arr) { it in
                                HStack(spacing: 14) {
                                    Text("\(pad(Calendar.current.component(.hour, from: it.date))):\(pad(Calendar.current.component(.minute, from: it.date)))")
                                        .font(.body.monospacedDigit().weight(.semibold))
                                        .frame(width: 52, alignment: .leading)
                                    Text(it.job.label).lineLimit(1).truncationMode(.middle)
                                    Spacer()
                                    if it.job.status == .failed {
                                        Label("上次失敗", systemImage: "exclamationmark.triangle.fill")
                                            .labelStyle(.iconOnly).foregroundStyle(.orange).help("上次執行失敗")
                                    }
                                }
                                .contentShape(Rectangle())
                                .onTapGesture {
                                    store.selection = it.job.id
                                    store.section = it.job.scope == .user ? .mine : .system
                                }
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle("即將執行")
        .toolbar {
            ToolbarItemGroup {
                Picker("範圍", selection: $days) {
                    Text("今天").tag(1)
                    Text("3 天").tag(3)
                    Text("7 天").tag(7)
                    Text("30 天").tag(30)
                }
                .pickerStyle(.segmented)
                Toggle("包含系統與第三方", isOn: $includeSystem)
            }
        }
    }

    func build() -> [UpcomingItem] {
        let now = Date()
        let until: Date = days == 1
            ? Calendar.current.date(bySettingHour: 23, minute: 59, second: 59, of: now) ?? now
            : now.addingTimeInterval(Double(days) * 86400)
        var items: [UpcomingItem] = []
        let source = includeSystem ? store.myJobs + store.systemJobs : store.myJobs
        for j in source where j.loaded == true && j.disabled != true {
            for d in calRuns(calEntries(j.plist), from: now, until: until, limit: 200) {
                items.append(UpcomingItem(date: d, job: j))
            }
        }
        return Array(items.sorted { $0.date < $1.date }.prefix(1000))
    }
}

// MARK: - 說明與工具

struct HelpView: View {
    @Environment(AppStore.self) private var store
    @StateVar private var wakeTime = Calendar.current.date(bySettingHour: 8, minute: 40, second: 0, of: Date()) ?? Date()
    @StateVar private var wakeDays = "MTWRF"

    var body: some View {
        let s = store.sysInfo
        Form {
            Section {
                tip("為什麼 Mac 睡著時沒有執行？", "睡眠中不會執行排程。「每天／平日」這類定時排程會在喚醒後補跑一次；「每隔一段時間」錯過的不會補跑。需要準時執行，可以用下方的「定時喚醒」。")
                tip("手動執行正常，排程卻失敗？", "排程執行時的環境和終端機不同：不會讀 .zshrc，PATH 只有系統預設。請用完整路徑指定 Python（例如專案的 .venv/bin/python），或改用「Shell 指令」類型。")
                tip("出現 Operation not permitted？", "程式存取「文件／桌面／下載」或外接硬碟被 macOS 隱私權保護擋下。到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」加入對應的程式（例如 python3）。")
                tip("日誌是空的？", "Python 會把輸出暫存起來。新增排程時已預設 PYTHONUNBUFFERED=1；舊排程可以在進階設定的環境變數加上這一行。")
                tip("結束碼是什麼意思？", "0 是成功；1 通常是程式本身出錯（看日誌）；78 或 127 多半是找不到程式或路徑錯誤。")
                tip("修改後沒有生效？", "儲存時勾選「儲存後套用」就會自動重新載入。")
            } header: {
                Text("常見問題")
            }

            Section {
                HStack {
                    Picker("日子", selection: $wakeDays) {
                        Text("週一～五").tag("MTWRF")
                        Text("每天").tag("MTWRFSU")
                        Text("週末").tag("SU")
                    }
                    .fixedSize()
                    DatePicker("時間", selection: $wakeTime, displayedComponents: .hourAndMinute).fixedSize()
                    Spacer()
                    Button("設定") {
                        store.adminRequest = AdminRequest(title: "設定定時喚醒", message: "讓 Mac 在指定時間自動喚醒，排程就能準時執行。",
                                                          commands: ["/usr/bin/pmset repeat wakeorpoweron \(wakeDays) \(wakeTimeString)"])
                    }
                    Button("取消喚醒") {
                        store.adminRequest = AdminRequest(title: "取消定時喚醒", message: "取消所有重複的喚醒排程。", commands: ["/usr/bin/pmset repeat cancel"])
                    }
                }
                LabeledContent("目前設定") {
                    Text(s.pmset.isEmpty ? "沒有" : s.pmset).font(.caption.monospaced()).multilineTextAlignment(.trailing).textSelection(.enabled)
                }
            } header: {
                Text("定時喚醒")
            } footer: {
                Text("建議設定在排程前幾分鐘，例如排程 08:45，喚醒設 08:40。需要輸入管理員密碼。")
            }

            Section("資訊") {
                LabeledContent("macOS", value: s.macOS)
                LabeledContent("我的排程存放位置") {
                    Button(Scope.user.dir.path) { NSWorkspace.shared.open(Scope.user.dir) }.buttonStyle(.link)
                }
                LabeledContent("備份資料夾") {
                    Button(BACKUP_DIR.path) {
                        try? FileManager.default.createDirectory(at: BACKUP_DIR, withIntermediateDirectories: true)
                        NSWorkspace.shared.open(BACKUP_DIR)
                    }
                    .buttonStyle(.link)
                }
            }
        }
        .formStyle(.grouped)
        .navigationTitle("說明與工具")
    }

    var wakeTimeString: String {
        let c = Calendar.current.dateComponents([.hour, .minute], from: wakeTime)
        return "\(pad(c.hour ?? 8)):\(pad(c.minute ?? 40)):00"
    }

    func tip(_ t: String, _ d: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(t).fontWeight(.semibold)
            Text(d).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, 2)
    }
}
