"""Run a short simulated operation using the public Python SDK."""

import argparse

from eng_resource import Claim, Client, Intent, LeaseMode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket")
    args = parser.parse_args()
    client = Client.local(args.socket, project="thermal-capture")
    lease = client.acquire([Claim("sim-camera", "capture", LeaseMode.EXCLUSIVE)], Intent.TEST_EXECUTE, 30)
    print(f"Lease {lease.lease_id} covers {len(lease.claims)} simulated resources")
    result = client.release(lease.lease_id, lease.revision)
    print(f"Lease is {result.state.value}")


if __name__ == "__main__":
    main()
