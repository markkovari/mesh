//! GET /{key} reads and PUT /{key} writes one entry of the NATS KV bucket.
wit_bindgen::generate!({ world: "kv", path: "../wit", generate_all });

use exports::wasi::http::handler::Guest;
use wasi::http::types::{ErrorCode, Fields, Method, Request, Response};
use wasmcloud::keyvalue::{store, types::Error};

const BUCKET: &str = "bench";

struct Kv;
export!(Kv);

impl Guest for Kv {
    async fn handle(request: Request) -> Result<Response, ErrorCode> {
        let path = request.get_path_with_query().unwrap_or_default();
        let key = path.trim_start_matches('/').split('?').next().unwrap_or("").to_string();
        let (status, body) = match (request.get_method(), key.is_empty()) {
            (_, true) => (400, None),
            (Method::Get, _) => read(key).await.unwrap_or((500, None)),
            (Method::Put, _) => write(key, request).await.unwrap_or((500, None)),
            _ => (405, None),
        };
        Ok(respond(status, body))
    }
}

async fn read(key: String) -> Result<(u16, Option<Vec<u8>>), Error> {
    let value = store::open(BUCKET.to_string()).await?.get(key).await?;
    Ok(if value.is_some() { (200, value) } else { (404, None) })
}

async fn write(key: String, request: Request) -> Result<(u16, Option<Vec<u8>>), Error> {
    let (_, received) = wit_future::new(|| Ok(()));
    let (body, _trailers) = Request::consume_body(request, received);
    let value = body.collect().await;
    store::open(BUCKET.to_string()).await?.set(key, value, None).await?;
    Ok((204, None))
}

fn respond(status: u16, body: Option<Vec<u8>>) -> Response {
    let (_, trailers) = wit_future::new(|| Ok(None));
    let contents = body.map(|bytes| {
        let (mut tx, rx) = wit_stream::new();
        wit_bindgen::spawn_local(async move { tx.write_all(bytes).await; });
        rx
    });
    let (response, _sent) = Response::new(Fields::new(), contents, trailers);
    response.set_status_code(status).expect("valid status");
    response
}
