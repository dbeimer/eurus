import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createServer } from "node:http";
import { randomBytes, randomUUID, createHash } from "node:crypto";

const redirectUri = "http://127.0.0.1:1455/auth/callback";
const resource = "https://api.openai.com/v1";
const verifier = randomBytes(32).toString("base64url");
const challenge = createHash("sha256").update(verifier).digest("base64url");

const state = randomUUID();
const nonce = randomUUID();

const params = new URLSearchParams({
  client_id: "dynamic_agent_client",
  agent_name_hint: "Eurus",
  ext_agent_host_id: `urn:uuid:${randomUUID()}`,
  response_type: "code",
  redirect_uri: redirectUri,
  scope:
    "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct",
  resource,
  state,
  nonce,
  code_challenge_method: "S256",
  code_challenge: challenge,
});

const server = createServer(async (req, res) => {
  const url = new URL(req.url, redirectUri);
  if (url.pathname !== "/auth/callback") {
    res.writeHead(404).end();
    return;
  }

  try {
    if (url.searchParams.get("state") !== state) {
      throw new Error("Invalid OAuth state");
    }

    const error = url.searchParams.get("error");
    if (error) throw new Error(error);

    const code = url.searchParams.get("code");
    const clientId = url.searchParams.get("client_id");

    if (!code || !clientId) {
      throw new Error("Missing code or issued client_id");
    }

    const response = await fetch(
      "https://auth.openai.com/api/accounts/oauth/token",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
        },
        body: new URLSearchParams({
          grant_type: "authorization_code",
          client_id: clientId,
          code,
          code_verifier: verifier,
          redirect_uri: redirectUri,
          resource,
        }),
      },
    );

    const tokens = await response.json();
    if (!response.ok) {
      throw new Error(JSON.stringify(tokens));
    }

    const directory = fileURLToPath(new URL("../storage/auth/", import.meta.url));
    mkdirSync(directory, { recursive: true, mode: 0o700 });
    writeFileSync(directory + "openai-oauth.json", JSON.stringify({
      ...tokens, client_id: clientId,
      expires_at: Date.now() / 1000 + Number(tokens.expires_in || 0),
    }), { mode: 0o600 });
    console.log("Sesión guardada. Ya puedes iniciar Eurus.");

    res.end("Autorización completada. Puedes volver a Eurus.");
  } catch (err) {
    console.error("No se pudo completar la autorización. Vuelve a intentar el login.");
    res.writeHead(400).end("Error de autenticacion");
  } finally {
    server.close();
  }
});

server.listen(1455, "127.0.0.1", () => {
  console.log(
    "Abre esta URL en tu navegador:\n" +
      "https://auth.openai.com/api/accounts/authorize?" +
      params.toString(),
  );
});
