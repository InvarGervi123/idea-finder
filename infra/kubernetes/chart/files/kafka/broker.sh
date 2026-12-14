#!/bin/sh
set -eu
umask 027
export LOG_DIR=/tmp/kafka-logs
config=/tmp/idea-kafka.properties
cat > "$config" <<PROPERTIES
process.roles=broker,controller
node.id=1
controller.quorum.voters=1@127.0.0.1:9093
listeners=CLIENT://0.0.0.0:9092,CONTROLLER://127.0.0.1:9093
advertised.listeners=CLIENT://${KAFKA_ADVERTISED_HOST:?}:9092
listener.security.protocol.map=CLIENT:PLAINTEXT,CONTROLLER:PLAINTEXT
controller.listener.names=CONTROLLER
inter.broker.listener.name=CLIENT
log.dirs=/var/lib/kafka/data/logs
log.segment.bytes=67108864
log.retention.check.interval.ms=60000
offsets.topic.replication.factor=1
offsets.topic.num.partitions=12
transaction.state.log.replication.factor=1
transaction.state.log.min.isr=1
default.replication.factor=1
min.insync.replicas=1
auto.create.topics.enable=false
group.initial.rebalance.delay.ms=500
num.network.threads=2
num.io.threads=4
PROPERTIES
if [ ! -f /var/lib/kafka/data/logs/meta.properties ]; then
  /opt/kafka/bin/kafka-storage.sh format --cluster-id "${KAFKA_CLUSTER_ID:?}" --config "$config"
fi
exec /opt/kafka/bin/kafka-server-start.sh "$config"
