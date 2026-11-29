import Capacitor
import Foundation

final class HydroAgentViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(HydroAgentTransfers())
    }
}

private final class TransferRedirectPolicy: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        // The API uses canonical URLs. Never forward session or CSRF headers on redirects.
        completionHandler(nil)
    }
}

@objc(HydroAgentTransfers)
final class HydroAgentTransfers: CAPPlugin, CAPBridgedPlugin {
    let identifier = "HydroAgentTransfers"
    let jsName = "HydroAgentTransfers"
    let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "upload", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "download", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "cancel", returnType: CAPPluginReturnPromise),
    ]

    private let files = FileManager.default
    private let lock = NSLock()
    private var tasks: [String: URLSessionTask] = [:]
    private let session: URLSession = {
        let configuration = URLSessionConfiguration.default
        configuration.httpCookieStorage = HTTPCookieStorage.shared
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 60
        configuration.timeoutIntervalForResource = 30 * 60
        return URLSession(configuration: configuration, delegate: TransferRedirectPolicy(), delegateQueue: nil)
    }()

    override func load() {
        // A share extension may still be reading a handed-off file when the sheet closes.
        let root = transferRoot
        DispatchQueue.global(qos: .utility).async {
            let files = FileManager.default
            let cutoff = Date().addingTimeInterval(-24 * 60 * 60)
            let directories = (try? files.contentsOfDirectory(at: root, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
            for directory in directories {
                if let date = try? directory.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate,
                   date < cutoff {
                    try? files.removeItem(at: directory)
                }
            }
        }
    }

    private var transferRoot: URL {
        files.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("mobile-transfers", isDirectory: true)
    }

    private func directory(_ id: String) -> URL {
        transferRoot.appendingPathComponent(id, isDirectory: true)
    }

    private func apiURL(_ value: String?) -> URL? {
        guard let value, let target = URLComponents(string: value),
              let originValue = Bundle.main.object(forInfoDictionaryKey: "HydroAgentAPIOrigin") as? String,
              let origin = URLComponents(string: originValue),
              target.scheme == "https",
              target.host?.lowercased() == origin.host?.lowercased(),
              (target.port ?? 443) == (origin.port ?? 443),
              target.user == nil, target.password == nil, target.fragment == nil,
              target.path.hasPrefix("/api/web/v1/") else { return nil }
        return target.url
    }

    private func start(_ task: URLSessionTask, id: String, call: CAPPluginCall) {
        lock.lock()
        if tasks[id] != nil {
            lock.unlock()
            call.reject("Transfer already in progress")
            return
        }
        tasks[id] = task
        lock.unlock()
        task.resume()
    }

    private func finish(_ id: String) {
        lock.lock()
        tasks.removeValue(forKey: id)
        lock.unlock()
    }

    private func resolve(_ call: CAPPluginCall, response: HTTPURLResponse, text: String? = nil, uri: URL? = nil) {
        let headers = response.allHeaderFields.reduce(into: [String: String]()) { result, field in
            if let name = field.key as? String, name.caseInsensitiveCompare("Content-Type") == .orderedSame {
                result[name] = String(describing: field.value)
            }
        }
        var result: [String: Any] = ["status": response.statusCode, "headers": headers]
        if let text { result["text"] = text }
        if let uri { result["uri"] = uri.absoluteString }
        call.resolve(result)
    }

    @objc func upload(_ call: CAPPluginCall) {
        guard let id = call.getString("id"), UUID(uuidString: id) != nil,
              let url = apiURL(call.getString("url")),
              let method = call.getString("method")?.uppercased(), ["POST", "PUT", "PATCH"].contains(method) else {
            call.reject("Invalid native upload")
            return
        }
        let source = directory(id).appendingPathComponent("request")
        guard files.isReadableFile(atPath: source.path) else {
            call.reject("Upload file is missing")
            return
        }

        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("capacitor://localhost", forHTTPHeaderField: "X-HydroAgent-Native-Origin")
        for (header, value) in call.getObject("headers") ?? [:] {
            if ["content-type", "x-hydroagent-csrf"].contains(header.lowercased()), let value = value as? String {
                request.setValue(value, forHTTPHeaderField: header)
            }
        }
        let task = session.uploadTask(with: request, fromFile: source) { [self] data, response, error in
            finish(id)
            guard let response = response as? HTTPURLResponse, error == nil else {
                call.reject(error?.localizedDescription ?? "Invalid upload response")
                return
            }
            resolve(call, response: response, text: data.map { String(decoding: $0, as: UTF8.self) })
        }
        start(task, id: id, call: call)
    }

    @objc func download(_ call: CAPPluginCall) {
        guard let id = call.getString("id"), UUID(uuidString: id) != nil,
              let url = apiURL(call.getString("url")), let fileName = call.getString("fileName"),
              !fileName.isEmpty, fileName != ".", fileName != "..", !fileName.contains("/"), !fileName.contains("\\") else {
            call.reject("Invalid native download")
            return
        }

        let directory = directory(id)
        var request = URLRequest(url: url)
        request.setValue("capacitor://localhost", forHTTPHeaderField: "X-HydroAgent-Native-Origin")
        let task = session.downloadTask(with: request) { [self] temporary, response, error in
            finish(id)
            guard let temporary, let response = response as? HTTPURLResponse, error == nil else {
                call.reject(error?.localizedDescription ?? "Invalid download response")
                return
            }
            do {
                if !(200..<300).contains(response.statusCode) {
                    let handle = try FileHandle(forReadingFrom: temporary)
                    defer { try? handle.close() }
                    let body = try handle.read(upToCount: 64 * 1024) ?? Data()
                    resolve(call, response: response, text: String(decoding: body, as: UTF8.self))
                    return
                }
                try files.createDirectory(at: directory, withIntermediateDirectories: true)
                let destination = directory.appendingPathComponent(fileName)
                try files.moveItem(at: temporary, to: destination)
                resolve(call, response: response, uri: destination)
            } catch {
                try? files.removeItem(at: directory)
                call.reject(error.localizedDescription)
            }
        }
        start(task, id: id, call: call)
    }

    @objc func cancel(_ call: CAPPluginCall) {
        if let id = call.getString("id") {
            lock.lock()
            let task = tasks[id]
            lock.unlock()
            task?.cancel()
        }
        call.resolve()
    }
}
