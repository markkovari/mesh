wit_bindgen::generate!({ world: "source-world", path: "../wit" });
struct Source;
/// Larger than any one read buffer downstream, so a correct run needs many partial reads.
const LINES: usize = 5000;
impl exports::demo::pipe::source::Guest for Source {
    async fn open() -> wit_bindgen::StreamReader<u8> {
        let (mut tx, rx) = wit_stream::new();
        wit_bindgen::spawn_local(async move {
            for i in 0..LINES {
                let left = tx.write_all(format!("line {i} from rust\n").into_bytes()).await;
                assert!(left.is_empty(), "reader went away");
            }
        });
        rx
    }
}
export!(Source);
