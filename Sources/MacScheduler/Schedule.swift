import Foundation

let WD = ["日", "一", "二", "三", "四", "五", "六"]

func pad(_ n: Int) -> String { String(format: "%02d", n) }

// MARK: - StartCalendarInterval

struct CalEntry: Identifiable, Equatable {
    var id = UUID()
    var month: Int?
    var day: Int?
    var weekday: Int?
    var hour: Int?
    var minute: Int?

    init(month: Int? = nil, day: Int? = nil, weekday: Int? = nil, hour: Int? = nil, minute: Int? = nil) {
        self.month = month
        self.day = day
        self.weekday = weekday
        self.hour = hour
        self.minute = minute
    }

    init(dict: [String: Any]) {
        month = intVal(dict["Month"])
        day = intVal(dict["Day"])
        weekday = intVal(dict["Weekday"]).map { $0 % 7 }
        hour = intVal(dict["Hour"])
        minute = intVal(dict["Minute"])
    }

    var dict: [String: Any] {
        var d: [String: Any] = [:]
        if let month { d["Month"] = month }
        if let day { d["Day"] = day }
        if let weekday { d["Weekday"] = weekday }
        if let hour { d["Hour"] = hour }
        if let minute { d["Minute"] = minute }
        return d
    }
}

func calEntries(_ p: [String: Any]?) -> [CalEntry] {
    guard let c = p?["StartCalendarInterval"] else { return [] }
    if let a = c as? [[String: Any]] { return a.map { CalEntry(dict: $0) } }
    if let d = c as? [String: Any] { return [CalEntry(dict: d)] }
    return []
}

func wdText(_ u: [Int]) -> String {
    if u == [1, 2, 3, 4, 5] { return "平日（週一～五）" }
    if u == [0, 6] { return "週末" }
    if u.count == 7 { return "每天" }
    return "週" + u.map { WD[$0] }.joined(separator: "、")
}

func timeStr(_ e: CalEntry) -> String {
    switch (e.hour, e.minute) {
    case let (h?, m?): return "\(pad(h)):\(pad(m))"
    case let (h?, nil): return "\(pad(h)):00–\(pad(h)):59 每分鐘"
    case let (nil, m?): return "每小時第 \(m) 分"
    default: return "每分鐘"
    }
}

func describeCal(_ entries: [CalEntry]) -> [String] {
    var order: [String] = []
    var groups: [String: (e: CalEntry, wds: [Int], all: Bool)] = [:]
    for e in entries {
        let k = "\(e.month ?? -1)|\(e.day ?? -1)|\(e.hour ?? -1)|\(e.minute ?? -1)"
        if groups[k] == nil {
            groups[k] = (e, [], false)
            order.append(k)
        }
        if let w = e.weekday { groups[k]!.wds.append(w % 7) } else { groups[k]!.all = true }
    }
    return order.map { k in
        let g = groups[k]!
        var d = ""
        if let m = g.e.month { d += "\(m) 月 " }
        if let day = g.e.day { d += (g.e.month != nil ? "" : "每月 ") + "\(day) 日 " }
        if !g.all && !g.wds.isEmpty {
            let u = Array(Set(g.wds)).sorted()
            d += (g.e.day != nil ? "或 " : "") + wdText(u) + " "
        }
        if d.isEmpty && g.e.hour != nil { d = "每天 " }
        return (d + timeStr(g.e)).trimmingCharacters(in: .whitespaces)
    }
}

func fmtSec(_ s: Int) -> String {
    if s <= 0 { return "—" }
    if s % 86400 == 0 { return "\(s / 86400) 天" }
    if s % 3600 == 0 { return "\(s / 3600) 小時" }
    if s % 60 == 0 { return "\(s / 60) 分鐘" }
    return "\(s) 秒"
}

func describeSchedule(_ p: [String: Any]?) -> [String] {
    guard let p else { return ["—"] }
    var out = describeCal(calEntries(p))
    if let s = intVal(p["StartInterval"]), s > 0 { out.append("每 " + fmtSec(s)) }
    if boolVal(p["RunAtLoad"]) { out.append("載入／登入時") }
    if let ka = p["KeepAlive"] {
        if ka is [String: Any] { out.append("條件式常駐") } else if boolVal(ka) { out.append("常駐（結束即重啟）") }
    }
    if let w = p["WatchPaths"] as? [String], !w.isEmpty { out.append("監看 \(w.count) 個路徑") }
    if let q = p["QueueDirectories"] as? [String], !q.isEmpty { out.append("佇列資料夾") }
    if boolVal(p["StartOnMount"]) { out.append("掛載磁碟時") }
    if out.isEmpty { out.append("無觸發（手動）") }
    return out
}

private func matchDay(_ e: CalEntry, _ d: Date, _ cal: Calendar) -> Bool {
    let c = cal.dateComponents([.month, .day, .weekday], from: d)
    if let m = e.month, c.month != m { return false }
    let dayOk = e.day == nil || c.day == e.day
    let wdOk = e.weekday == nil || ((c.weekday ?? 1) - 1) == e.weekday
    if e.day != nil && e.weekday != nil { return dayOk || wdOk }
    return dayOk && wdOk
}

func calRuns(_ entries: [CalEntry], from: Date, until: Date, limit: Int = 500) -> [Date] {
    guard !entries.isEmpty else { return [] }
    let cal = Calendar.current
    var out: [Date] = []
    var day = cal.startOfDay(for: from)
    while day <= until && out.count < limit {
        var mins = Set<Int>()
        for e in entries where matchDay(e, day, cal) {
            let hs = e.hour.map { [$0] } ?? Array(0..<24)
            let ms = e.minute.map { [$0] } ?? Array(0..<60)
            for h in hs { for m in ms { mins.insert(h * 60 + m) } }
        }
        for t in mins.sorted() {
            if let d = cal.date(bySettingHour: t / 60, minute: t % 60, second: 0, of: day), d > from, d <= until {
                out.append(d)
                if out.count >= limit { break }
            }
        }
        guard let next = cal.date(byAdding: .day, value: 1, to: day) else { break }
        day = next
    }
    return out
}

func nextRuns(_ p: [String: Any]?, _ n: Int = 1) -> [Date] {
    let e = calEntries(p)
    if e.isEmpty { return [] }
    let now = Date()
    return calRuns(e, from: now, until: now.addingTimeInterval(400 * 86400), limit: n)
}

func fmtWhen(_ d: Date) -> String {
    let cal = Calendar.current
    let diff = cal.dateComponents([.day], from: cal.startOfDay(for: Date()), to: cal.startOfDay(for: d)).day ?? 0
    let c = cal.dateComponents([.month, .day, .weekday, .hour, .minute], from: d)
    let pre: String
    switch diff {
    case 0: pre = "今天"
    case 1: pre = "明天"
    case 2: pre = "後天"
    default: pre = "\(c.month!)/\(c.day!)（\(WD[(c.weekday ?? 1) - 1])）"
    }
    return "\(pre) \(pad(c.hour!)):\(pad(c.minute!))"
}

func fmtDay(_ d: Date) -> String {
    let c = Calendar.current.dateComponents([.month, .day, .weekday], from: d)
    let w = fmtWhen(d).components(separatedBy: " ").first ?? ""
    return "\(w)　\(c.month!)/\(c.day!)（週\(WD[(c.weekday ?? 1) - 1])）"
}

func fmtRel(_ d: Date) -> String {
    let m = max(0, Int((d.timeIntervalSinceNow / 60).rounded()))
    if m < 60 { return "\(m) 分鐘後" }
    let h = m / 60
    if h < 48 { return "\(h) 小時 \(m % 60) 分後" }
    return "\(h / 24) 天後"
}

func fmtDate(_ d: Date?) -> String {
    guard let d else { return "—" }
    let f = DateFormatter()
    f.dateFormat = "yyyy/MM/dd HH:mm"
    return f.string(from: d)
}

