"""Measures the LiveKit channel on its own: how long an event and an RPC take, and whether the
audio arrives late, with the channel quiet and with it loaded with big data (manifesto 4.5).

It needs a LiveKit server of its own, never the one Eurus is using:

    livekit-server --config <a config on other ports> &
    python scripts/channel_probe.py --url ws://127.0.0.1:7980 --key devkey --secret <secret>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time

from livekit import api, rtc

RATE, FRAME = 48000, 960  # 20 ms of mono audio


def token(key: str, secret: str, identity: str) -> str:
    grant = api.VideoGrants(room_join=True, room="probe")
    return api.AccessToken(key, secret).with_identity(identity).with_grants(grant).to_jwt()


def summary(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    at = lambda q: round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 1)  # noqa: E731
    return {"n": len(ordered), "p50": at(0.5), "p95": at(0.95), "max": round(ordered[-1], 1)}


async def phase(sender: rtc.Room, receiver: rtc.Room, seconds: float, load_kb: int) -> dict:
    events: list[float] = []
    gaps: list[float] = []
    rpcs: list[float] = []
    last = [0.0]

    def on_data(packet: rtc.DataPacket) -> None:
        if packet.topic == "probe":
            events.append((time.time() - json.loads(packet.data)["at"]) * 1000)

    receiver.on("data_received", on_data)

    async def listen(track: rtc.Track) -> None:
        async for _ in rtc.AudioStream(track):
            now = time.perf_counter()
            if last[0]:
                gaps.append((now - last[0]) * 1000)
            last[0] = now

    tracks = [
        p.track
        for r in receiver.remote_participants.values()
        for p in r.track_publications.values()
        if p.track
    ]
    listener = asyncio.create_task(listen(tracks[0]))
    me = sender.local_participant
    filler = b"x" * 14000  # what a full RPC reply weighs
    end = time.perf_counter() + seconds

    async def flood() -> None:
        while time.perf_counter() < end:
            for _ in range(load_kb // 14):
                await me.publish_data(filler, topic="load")
            await asyncio.sleep(1)

    async def tick() -> None:
        while time.perf_counter() < end:
            await me.publish_data(json.dumps({"at": time.time()}), topic="probe")
            start = time.perf_counter()
            await me.perform_rpc(destination_identity="receiver", method="echo", payload="x")
            rpcs.append((time.perf_counter() - start) * 1000)
            await asyncio.sleep(0.1)

    await asyncio.gather(tick(), flood())
    await asyncio.sleep(0.5)
    listener.cancel()
    receiver.off("data_received", on_data)
    return {"event_ms": summary(events), "rpc_ms": summary(rpcs), "audio_gap_ms": summary(gaps)}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--secret", required=True)
    parser.add_argument("--seconds", type=float, default=15)
    parser.add_argument("--load-kb", type=int, default=700, help="data per second when loaded")
    args = parser.parse_args()

    sender, receiver = rtc.Room(), rtc.Room()
    await receiver.connect(args.url, token(args.key, args.secret, "receiver"))
    await sender.connect(args.url, token(args.key, args.secret, "sender"))

    async def echo(data: rtc.RpcInvocationData) -> str:
        return data.payload

    receiver.local_participant.register_rpc_method("echo", echo)

    source = rtc.AudioSource(RATE, 1)
    track = rtc.LocalAudioTrack.create_audio_track("probe", source)
    await sender.local_participant.publish_track(track)

    async def speak() -> None:
        frame = rtc.AudioFrame(bytes(FRAME * 2), RATE, 1, FRAME)
        while True:
            await source.capture_frame(frame)

    speaking = asyncio.create_task(speak())
    await asyncio.sleep(2)  # the receiver subscribes
    result = {
        "quiet": await phase(sender, receiver, args.seconds, 0),
        "loaded": await phase(sender, receiver, args.seconds, args.load_kb),
    }
    speaking.cancel()
    await sender.disconnect()
    await receiver.disconnect()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
