const String application = 'educhat';
const int wireVersion = 1;

const int udpTrackerPort = 5000;
const int udpChatPort = 5001;
const int tcpBulkPort = 5002;

const int maxUdpDatagram = 1200;
const int groupTextMax = 350;
const int groupMessageMax = 800;
const int dmTextMax = 384;
const int displayNameMax = 32;
const int bioMax = 200;
const int seenWindow = 20000;
const int seqWindow = 64;
const int historyLimit = 200;

const int registryRetryMs = 30000;
const int presenceTimeoutMs = 2000;
const int dmRequestTimeoutMs = 65000;
const int dmAckTimeoutMs = 5000;
const int fileOfferTtlMs = 600000;
const int fileMaxBytes = 200 * 1024 * 1024;
const int tcpHeaderMax = 8192;
const int tcpIdleTimeoutMs = 30000;

const List<String> channels = ['vlan', 'university'];
