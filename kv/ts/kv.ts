/** GET /{key} reads and PUT /{key} writes one entry of the NATS KV bucket. */
// @ts-ignore: provided by the component host
import { Fields, Request, Response } from "wasi:http/types@0.3.2";
// @ts-ignore: provided by the component host
import { open } from "wasmcloud:keyvalue/store@0.2.0";

/** Stream and future factories componentize-qjs installs. */
declare const wit: {
  Stream: any;
  Future: any;
};
type Reply = { status: number; body?: Uint8Array };
const BUCKET = "bench";

async function read(key: string): Promise<Reply> {
  const bucket = await open(BUCKET);
  const body: Uint8Array | undefined = await bucket.get(key);
  return body === undefined ? { status: 404 } : { status: 200, body };
}

async function write(key: string, request: any): Promise<Reply> {
  const received = wit.Future.from({ tag: "ok" }, wit.Future.RESULT_VOID_ERROR_CODE);
  const [body] = Request.consumeBody(request, received.readable);
  const chunks: Uint8Array[] = [];
  let size = 0;
  for await (const chunk of body) {
    chunks.push(chunk);
    size += chunk.length;
  }
  const value = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) {
    value.set(chunk, at);
    at += chunk.length;
  }
  const bucket = await open(BUCKET);
  await bucket.set(key, value, undefined);
  return { status: 204 };
}

function respond({ status, body }: Reply): any {
  const trailers = wit.Future.from({ tag: "ok", val: undefined }, wit.Future.RESULT_OPTION_OTHER_ERROR_CODE);
  const contents = body && wit.Stream.from([body], wit.Stream.U8).readable;
  const [response] = Response.new(new Fields(), contents, trailers.readable);
  response.setStatusCode(status);
  return response;
}

export const handler = {
  async handle(request: any): Promise<any> {
    const key = (request.getPathWithQuery() ?? "").replace(/^\/+/, "").split("?")[0];
    const method = request.getMethod().tag;
    if (key === "") return respond({ status: 400 });
    if (method !== "get" && method !== "put") return respond({ status: 405 });
    try {
      return respond(await (method === "get" ? read(key) : write(key, request)));
    } catch {
      return respond({ status: 500 });
    }
  },
};
