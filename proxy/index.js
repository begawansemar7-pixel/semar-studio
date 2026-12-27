// Forwards every request, unchanged, to the SEMAR server behind the tunnel.
// The VPC service decides where it goes; the host below only fills the Host header.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      return await env.SEMAR.fetch(new Request(`http://semar-studio:8080${url.pathname}${url.search}`, request));
    } catch (err) {
      return Response.json({ detail: "The SEMAR server is not reachable. Is it running?" }, { status: 502 });
    }
  },
};
