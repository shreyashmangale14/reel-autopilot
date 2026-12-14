// free-space: removes the Mac copy of files in a Google Drive folder that are ALREADY uploaded.
// Files still uploading are refused by macOS and left alone, so nothing can be lost.
// Usage: free-space <folder>   -> prints "freed=N waiting=M", exit 0 when nothing is waiting.
import Foundation
let SF_DATALESS: UInt32 = 0x40000000
let dir = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ".")
let names = (try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []
var freed = 0, waiting = 0
for n in names where !n.hasPrefix(".") {
    let u = dir.appendingPathComponent(n)
    var st = stat()
    guard stat(u.path, &st) == 0, (st.st_mode & S_IFMT) == S_IFREG else { continue }
    if st.st_flags & SF_DATALESS != 0 { continue }          // already only in the cloud
    do { try FileManager.default.evictUbiquitousItem(at: u); freed += 1 }
    catch { waiting += 1 }                                  // not uploaded yet
}
print("freed=\(freed) waiting=\(waiting)")
exit(waiting == 0 ? 0 : 1)
