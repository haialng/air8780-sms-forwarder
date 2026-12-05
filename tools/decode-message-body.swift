import Foundation

// Decode only caller-provided data in memory. No file, account, UI or network access.
let input = FileHandle.standardInput.readDataToEndOfFile()
do {
    guard let encoded = try JSONSerialization.jsonObject(with: input) as? [String], encoded.count <= 20 else {
        exit(2)
    }
    let result: [Any] = encoded.map { value in
        guard let data = Data(base64Encoded: value), data.count <= 524288 else { return NSNull() }
        let object: Any?
        if data.starts(with: Data("bplist".utf8)) {
            object = try? NSKeyedUnarchiver.unarchivedObject(ofClass: NSAttributedString.self, from: data)
        } else {
            object = NSUnarchiver.unarchiveObject(with: data)
        }
        return (object as? NSAttributedString)?.string as Any? ?? NSNull()
    }
    let output = try JSONSerialization.data(withJSONObject: result)
    FileHandle.standardOutput.write(output)
} catch { exit(2) }
