// Draws the widget at each macOS size, to look at without the widget gallery. Reads the real
// widget.json, or the file given after the output folder.
//
//     packaging/macos/widget/render.sh OUT_DIR [widget.json]
import AppKit
import SwiftUI
import WidgetKit

@MainActor
func save<V: View>(_ view: V, width: CGFloat, height: CGFloat, to path: String) {
    let framed = view.padding(16).frame(width: width, height: height).background(Color(nsColor: .windowBackgroundColor))
    let renderer = ImageRenderer(content: framed)
    renderer.scale = 2
    guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
          let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) else { fatalError("render failed") }
    try! png.write(to: URL(fileURLWithPath: path))
}

@main
struct Render {
    @MainActor
    static func main() {
        let args = CommandLine.arguments
        let out = args[1]
        var entry = load(at: .now)
        if args.count > 2 {
            let decoder = JSONDecoder()
            decoder.dateDecodingStrategy = .iso8601
            entry = Entry(date: .now, snapshot: try! decoder.decode(Snapshot.self, from: Data(contentsOf: URL(fileURLWithPath: args[2]))))
        }
        save(GpuView(entry: entry, family: .systemSmall), width: 170, height: 170, to: "\(out)/small.png")
        save(GpuView(entry: entry, family: .systemMedium), width: 364, height: 170, to: "\(out)/medium.png")
        save(GpuView(entry: entry, family: .systemLarge), width: 364, height: 382, to: "\(out)/large.png")
        print("rendered \(entry.snapshot?.servers.count ?? 0) servers into \(out)")
    }
}
