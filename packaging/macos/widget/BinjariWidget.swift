// The Binjari widget: which GPUs on your servers are free. It reads widget.json, which the app
// rewrites on every poll and asks macOS to redraw when a GPU is freed or taken.
import OSLog
import SwiftUI
import WidgetKit

private let log = Logger(subsystem: "io.github.oxeunn.binjari.widget", category: "widget")
private let freeColor = Color(red: 0.12, green: 0.62, blue: 0.33)  // the app's --ok
private let busyColor = Color(red: 0.85, green: 0.47, blue: 0.02)  // the app's --warn
private let downColor = Color(red: 0.86, green: 0.15, blue: 0.15)  // the app's --hot

struct Gpu: Decodable, Hashable {
    let free: Bool
    let util: Int
    let users: [String]
}

struct Server: Decodable, Hashable {
    let alias: String
    let down: Bool
    let gpus: [Gpu]

    var free: Int { gpus.filter(\.free).count }
}

struct Snapshot: Decodable {
    let updated: Date
    let running: Bool
    let servers: [Server]
}

struct Entry: TimelineEntry {
    let date: Date
    let snapshot: Snapshot?

    /// The app quit, or stopped writing (it rewrites every 10 seconds while it runs).
    var off: Bool { snapshot.map { !$0.running || date.timeIntervalSince($0.updated) > 300 } ?? true }
}

/// The real home folder: inside the sandbox NSHomeDirectory() is the widget's container.
private func dataFile() -> URL {
    let home = getpwuid(getuid()).flatMap { $0.pointee.pw_dir.map { String(cString: $0) } } ?? NSHomeDirectory()
    return URL(fileURLWithPath: home).appendingPathComponent("Library/Application Support/Binjari/widget.json")
}

func load(at date: Date) -> Entry {
    do {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        let snapshot = try decoder.decode(Snapshot.self, from: Data(contentsOf: dataFile()))
        log.notice("read \(snapshot.servers.count) servers")
        return Entry(date: date, snapshot: snapshot)
    } catch {
        log.error("could not read widget.json: \(error.localizedDescription, privacy: .public)")
        return Entry(date: date, snapshot: nil)
    }
}

struct Provider: TimelineProvider {
    func placeholder(in context: Context) -> Entry { Entry(date: .now, snapshot: nil) }

    func getSnapshot(in context: Context, completion: @escaping (Entry) -> Void) { completion(load(at: .now)) }

    func getTimeline(in context: Context, completion: @escaping (Timeline<Entry>) -> Void) {
        // The app asks for a redraw when something changes; this only catches the app quitting
        // without saying so.
        completion(Timeline(entries: [load(at: .now)], policy: .after(.now.addingTimeInterval(15 * 60))))
    }
}

// MARK: - Views

/// One GPU: green when free; otherwise grey, filled from the bottom by its utilization.
struct Tile: View {
    let gpu: Gpu
    let user: Bool  // room for the user's name inside

    var body: some View {
        RoundedRectangle(cornerRadius: 3)
            .fill(gpu.free ? freeColor : Color.secondary.opacity(0.18))
            .overlay(alignment: .bottom) {
                if !gpu.free {
                    GeometryReader { box in
                        Rectangle().fill(busyColor.opacity(0.75))
                            .frame(height: box.size.height * CGFloat(min(max(gpu.util, 0), 100)) / 100)
                            .frame(maxHeight: .infinity, alignment: .bottom)
                    }
                }
            }
            .overlay {
                if user {
                    Text(gpu.free ? "free" : gpu.users.first ?? "")
                        .font(.system(size: 9, weight: .medium))
                        .foregroundStyle(gpu.free ? Color.white : Color.primary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.7)
                        .padding(.horizontal, 2)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 3))
    }
}

struct Header: View {
    let entry: Entry
    let servers: [Server]

    var body: some View {
        let free = servers.filter { !$0.down }.reduce(0) { $0 + $1.free }
        let total = servers.reduce(0) { $0 + $1.gpus.count }
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            Text("\(free)").font(.system(.title, design: .rounded).weight(.semibold).monospacedDigit())
                .foregroundStyle(free > 0 && !entry.off ? freeColor : Color.secondary)
            Text("/ \(total) free").font(.caption).foregroundStyle(.secondary)
            Spacer(minLength: 4)
            if entry.off, let updated = entry.snapshot?.updated {
                Text("Binjari is off · \(updated, style: .time)").font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            }
        }
    }
}

struct ServerRow: View {
    let server: Server
    let large: Bool

    var body: some View {
        if large {
            VStack(alignment: .leading, spacing: 3) {
                label
                if !server.down {
                    HStack(spacing: 3) { ForEach(Array(server.gpus.enumerated()), id: \.offset) { Tile(gpu: $1, user: true) } }
                        .frame(height: 18)
                }
            }
        } else {
            HStack(spacing: 6) {
                Text(server.alias).font(.caption.weight(.semibold)).lineLimit(1).frame(width: 84, alignment: .leading)
                if server.down {
                    Text("unreachable").font(.caption2).foregroundStyle(downColor)
                } else {
                    HStack(spacing: 2) { ForEach(Array(server.gpus.enumerated()), id: \.offset) { Tile(gpu: $1, user: false).frame(width: 12, height: 12) } }
                }
                Spacer(minLength: 0)
                if !server.down { Text("\(server.free)").font(.caption.monospacedDigit()).foregroundStyle(server.free > 0 ? freeColor : Color.secondary) }
            }
        }
    }

    private var label: some View {
        HStack(spacing: 4) {
            Text(server.alias).font(.caption.weight(.semibold)).lineLimit(1)
            Spacer(minLength: 4)
            if server.down {
                Text("unreachable").font(.caption2).foregroundStyle(downColor)
            } else {
                Text("\(server.free) of \(server.gpus.count) free").font(.caption2.monospacedDigit())
                    .foregroundStyle(server.free > 0 ? freeColor : Color.secondary)
            }
        }
    }
}

/// The small size: the count, then the servers that have room.
struct SmallList: View {
    let servers: [Server]

    var body: some View {
        let rows = servers.filter { $0.down || $0.free > 0 }
        VStack(alignment: .leading, spacing: 3) {
            ForEach(rows.prefix(4), id: \.self) { server in
                HStack {
                    Text(server.alias).font(.caption).lineLimit(1)
                    Spacer(minLength: 4)
                    Text(server.down ? "down" : "\(server.free)").font(.caption.monospacedDigit())
                        .foregroundStyle(server.down ? downColor : freeColor)
                }
            }
            if rows.isEmpty { Text("No free GPU").font(.caption).foregroundStyle(.secondary) }
        }
    }
}

struct GpuView: View {
    let entry: Entry
    let family: WidgetFamily

    var body: some View {
        VStack(alignment: .leading, spacing: family == .systemLarge ? 8 : 5) {
            if let servers = entry.snapshot?.servers, !servers.isEmpty {
                Header(entry: entry, servers: servers)
                Group {
                    switch family {
                    case .systemSmall: SmallList(servers: servers)
                    default:
                        let fits = family == .systemLarge ? 7 : 4
                        ForEach(servers.prefix(fits), id: \.self) { ServerRow(server: $0, large: family == .systemLarge) }
                        if servers.count > fits { Text("+\(servers.count - fits) more").font(.caption2).foregroundStyle(.secondary) }
                    }
                }
                .opacity(entry.off ? 0.5 : 1)
            } else {
                Text("Binjari").font(.headline)
                Text(entry.snapshot == nil ? "Open Binjari once to fill this in." : "Add a server in Binjari.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .containerBackground(.background, for: .widget)
    }
}

// MARK: - Widget

/// Hands the widget's size to the view, so the view itself can be drawn at any size (render.swift).
struct SizedFor<Content: View>: View {
    @Environment(\.widgetFamily) private var family
    let content: (WidgetFamily) -> Content

    var body: some View { content(family) }
}

#if !RENDER
@main
#endif
struct BinjariWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "BinjariGPUs", provider: Provider()) { entry in SizedFor { GpuView(entry: entry, family: $0) } }
            .configurationDisplayName("Free GPUs")
            .description("Which GPUs on your servers are free, and who is using the rest.")
            .supportedFamilies([.systemSmall, .systemMedium, .systemLarge])
    }
}
