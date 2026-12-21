// «Compartir › Eurus» (extensión de macOS, sin interfaz): deja lo que recibe en la bandeja del
// App Group y abre `eurus://share/<id>`; la app lo adjunta al chat de Eurus (app/finder.rs).
// Archivos: su ruta. Imágenes sin archivo (Fotos), en la bandeja. Enlaces y texto: al cuadro.
import Cocoa
import UniformTypeIdentifiers

let group = "49FP6NDY4Y.io.github.dbeimer.eurus"

@objc(ShareViewController)
class ShareViewController: NSViewController {
  override func loadView() { view = NSView(frame: .zero) }

  override func viewDidLoad() {
    super.viewDidLoad()
    Task { await share() }
  }

  func share() async {
    guard let context = extensionContext,
          let box = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
            .appendingPathComponent("inbox", isDirectory: true) else { return }
    try? FileManager.default.createDirectory(at: box, withIntermediateDirectories: true)
    var paths: [String] = []
    var texts: [String] = []
    for item in context.inputItems as? [NSExtensionItem] ?? [] {
      for provider in item.attachments ?? [] {
        let file = await load(provider, UTType.fileURL)
        if let url = file as? URL ?? (file as? Data).flatMap({ URL(dataRepresentation: $0, relativeTo: nil) }), url.isFileURL {
          paths.append(url.path)
        } else if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
          if let file = await image(provider, into: box) { paths.append(file) }
        } else if let url = await load(provider, UTType.url) as? URL {
          texts.append(url.absoluteString)
        } else if let text = await load(provider, UTType.plainText) as? String {
          texts.append(text)
        }
      }
      // What was written in the sheet, when the host shows a text field.
      if let note = item.attributedContentText?.string, !note.isEmpty { texts.append(note) }
    }
    let id = UUID().uuidString
    let payload: [String: Any] = ["paths": paths, "text": texts.joined(separator: "\n")]
    if let data = try? JSONSerialization.data(withJSONObject: payload),
       (try? data.write(to: box.appendingPathComponent("\(id).json"))) != nil,
       let url = URL(string: "eurus://share/\(id)") {
      NSWorkspace.shared.open(url)
    }
    context.completeRequest(returningItems: nil)
  }

  func load(_ provider: NSItemProvider, _ type: UTType) async -> NSSecureCoding? {
    guard provider.hasItemConformingToTypeIdentifier(type.identifier) else { return nil }
    return try? await provider.loadItem(forTypeIdentifier: type.identifier)
  }

  /// An image that is not a file (Photos, a page): saved as PNG in the inbox.
  func image(_ provider: NSItemProvider, into box: URL) async -> String? {
    let item = await load(provider, UTType.image)
    if let url = item as? URL, url.isFileURL { return url.path }
    let image = (item as? NSImage) ?? (item as? Data).flatMap(NSImage.init(data:))
    guard let tiff = image?.tiffRepresentation,
          let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) else { return nil }
    let file = box.appendingPathComponent("\(provider.suggestedName ?? "Imagen")-\(UUID().uuidString.prefix(6)).png")
    return (try? png.write(to: file)) != nil ? file.path : nil
  }
}
