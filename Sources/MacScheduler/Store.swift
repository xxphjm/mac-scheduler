import Foundation
import SwiftUI

@MainActor
@Observable
final class AppStore {
    var section: AppSection? = .mine
    var jobs: [Job] = []
    var loading = false
    var lastUpdate: Date?
    var showApple = false
    var search = ""
    var selection: Job.ID?
    var newDraft: JobDraft?
    var newDraftID = UUID()
    var showNewSheet = false
    var adminRequest: AdminRequest?
    var toast: Toast?
    var sysInfo = SystemInfo()

    /// 我的排程（~/Library/LaunchAgents）
    var myJobs: [Job] { jobs.filter { $0.scope == .user } }
    /// 系統與第三方軟體的項目
    var systemJobs: [Job] { jobs.filter { $0.scope != .user && (showApple || !$0.scope.isApple) } }

    func jobs(for section: AppSection) -> [Job] {
        let base = section == .system ? systemJobs : myJobs
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        if q.isEmpty { return base }
        return base.filter { $0.searchText.contains(q) }
    }

    var selectedJob: Job? {
        guard let selection else { return nil }
        return jobs.first { $0.id == selection }
    }

    var failedCount: Int { myJobs.filter { $0.status == .failed || $0.status == .parseError }.count }

    // MARK: 載入

    func refreshJobs() async {
        loading = true
        let apple = showApple
        let r = await Task.detached { Launchd.loadJobs(includeApple: apple) }.value
        jobs = r
        lastUpdate = Date()
        loading = false
    }

    func refreshAll() async {
        await refreshJobs()
        sysInfo = await Task.detached { SystemInfo.load() }.value
    }

    func show(_ msg: String, isError: Bool = false) {
        let t = Toast(text: msg, isError: isError)
        toast = t
        Task {
            try? await Task.sleep(nanoseconds: isError ? 8_000_000_000 : 3_500_000_000)
            if self.toast?.id == t.id { self.toast = nil }
        }
    }

    // MARK: 動作

    func perform(_ a: JobAction, _ job: Job) async {
        let r = await Task.detached { Launchd.perform(a, job: job) }.value
        if let req = r.admin {
            adminRequest = req
            return
        }
        if r.ok { show("\(a.title)完成" + (r.message.isEmpty ? "" : "\n" + r.message)) }
        else { show("\(a.title)失敗：\n" + r.message, isError: true) }
        await refreshJobs()
        if a == .delete && r.ok { selection = nil }
        if a == .start || a == .restart {
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            await refreshJobs()
        }
    }

    func runAdmin(_ req: AdminRequest) async {
        let cmd = req.commands.joined(separator: " && ")
        let r = await Task.detached { Shell.admin(cmd) }.value
        adminRequest = nil
        if r.ok { show("已以管理員身分完成：\(req.title)") }
        else if r.text.contains("-128") { show("已取消") }
        else { show("執行失敗：\n" + r.text, isError: true) }
        await refreshJobs()
        sysInfo = await Task.detached { SystemInfo.load() }.value
    }

    @discardableResult
    func save(dict: [String: Any], original: Job?, scope: Scope, reload: Bool) async -> Bool {
        let r = await Task.detached { Launchd.save(dict, original: original, scope: scope, reload: reload) }.value
        if let req = r.admin {
            adminRequest = req
            return false
        }
        show(r.message, isError: !r.ok || r.warning)
        guard r.ok else { return false }
        newDraft = nil
        await refreshJobs()
        if let p = r.path { selection = p.path }
        return true
    }

    func startNew(_ d: JobDraft) {
        selection = nil
        newDraft = d
        newDraftID = UUID()
        section = .mine
    }
}
