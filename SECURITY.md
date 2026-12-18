# Security

AURA processes camera input. Report vulnerabilities privately through GitHub Security Advisories on this repository ("Report a vulnerability"), not in public issues.

In scope: pairing token forgery or reuse, session hijacking, the WebSocket relay, the self-signed certificate flow, any path where video or landmarks leave the device without the player's action.

Design commitments: camera starts only after an explicit button press; landmarks are computed on the device that owns the camera; no identity matching or emotion inference; pairing tokens are HMAC-signed, single use and expire after 120 seconds.
