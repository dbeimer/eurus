// «Compartir › Eurus» (extensión de macOS, sin interfaz): deja lo que recibe en un portapapeles
// propio con nombre (no el general) y abre `eurus://share/<id>`; la app lo lee y lo adjunta al
// chat de Eurus (app/finder.rs). Archivos: su ruta. Lo que no tiene un archivo que la app pueda
// leer (fotos de Fotos, copias dentro de contenedores) va con sus bytes. Enlaces y texto: al
// cuadro. Sin App Group: con Developer ID, macOS no deja a la app (sin sandbox) leer su carpeta.
import Cocoa
import UniformTypeIdentifiers

let board = NSPasteboard.Name("io.github.dbeimer.eurus.share")

@objc(ShareViewController)
class ShareViewController: NSViewController {
  override func loadView() { view = NSView(frame: .zero) }

  override func viewDidLoad() {
    super.viewDidLoad()
    Task { await share() }
  }

  func share() async {
    guard let context = extensionContext else { return }
    var paths: [String] = []
    var files: [[String: String]] = []
    var texts: [String] = []
    for item in context.inputItems as? [NSExtensionItem] ?? [] {
      for provider in item.attachments ?? [] {
        let file = await load(provider, UTType.fileURL)
        if let url = file as? URL ?? (file as? Data).flatMap({ URL(dataRepresentation: $0, relativeTo: nil) }), url.isFileURL {
          if readableByApp(url) { paths.append(url.path) }
          else if let data = try? Data(contentsOf: url) { files.append(bytes(url.lastPathComponent, data)) }
        } else if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
          if let png = await image(provider) { files.append(bytes("\(provider.suggestedName ?? "Imagen").png", png)) }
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
    let payload: [String: Any] = ["id": id, "paths": paths, "files": files, "text": texts.joined(separator: "\n")]
    if let data = try? JSONSerialization.data(withJSONObject: payload),
       let json = String(data: data, encoding: .utf8),
       let url = URL(string: "eurus://share/\(id)") {
      let pb = NSPasteboard(name: board)
      pb.clearContents()
      pb.setString(json, forType: .string)
      NSWorkspace.shared.open(url)
    }
    context.completeRequest(returningItems: nil)
  }

  func bytes(_ name: String, _ data: Data) -> [String: String] {
    ["name": name, "data": data.base64EncodedString()]
  }

  /// A file in some app's container is out of Eurus' reach (macOS protects them): sent as bytes.
  func readableByApp(_ url: URL) -> Bool {
    !url.path.contains("/Library/Containers/") && !url.path.contains("/Library/Group Containers/")
      && !url.path.hasPrefix(NSTemporaryDirectory())
  }

  func load(_ provider: NSItemProvider, _ type: UTType) async -> NSSecureCoding? {
    guard provider.hasItemConformingToTypeIdentifier(type.identifier) else { return nil }
    return try? await provider.loadItem(forTypeIdentifier: type.identifier)
  }

  /// An image that is not a file (Photos, a page), as PNG bytes.
  func image(_ provider: NSItemProvider) async -> Data? {
    let item = await load(provider, UTType.image)
    if let url = item as? URL, url.isFileURL { return try? Data(contentsOf: url) }
    let image = (item as? NSImage) ?? (item as? Data).flatMap(NSImage.init(data:))
    guard let tiff = image?.tiffRepresentation else { return nil }
    return NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:])
  }
}
