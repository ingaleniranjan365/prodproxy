# LSM-DB restart data loss

A plain-first candidate from a real project; the background is in [docs/PLAIN_FIRST.md](../../docs/PLAIN_FIRST.md).

```bash
git clone https://github.com/ingaleniranjan365/lsmdb && cd lsmdb
./gradlew shadowJar                       # the Vert.x server, build/libs/com.lsmdb-vertx-fat.jar (Java 17+)
python3 ../prodproxy/examples/lsmdb/dataloss_test.py --repo .
```

The test needs only Python. It starts the server with its own data folder (never `~/data`), then:
1. writes many versions of many keys concurrently and out of timestamp order, and reads every key back;
2. restarts the server cleanly (SIGTERM) and reads again;
3. kills it with kill -9 halfway through a second round of writes, restarts it and reads again.

A key is lost if it's missing or returns a value older than the newest write the server acknowledged. Writes still in
flight at the kill don't count. The test exits 1 on any loss. Options: `--keys`, `--max-versions`, `--workers`,
`--seed`, `--keep` (keep the data folder).

Note: LSM-DB's GitHub repository doesn't yet have the build changes this needs (Gradle 9, Java 17, a fat jar of the
Vert.x server). They exist only in a local copy so far, so `./gradlew shadowJar` works once they are pushed.
