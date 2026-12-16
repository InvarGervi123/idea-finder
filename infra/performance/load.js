import http from 'k6/http';

const target = __ENV.LOAD_TARGET;
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(target || '')) {
    throw new Error('LOAD_TARGET must be an HTTP loopback URL with an explicit port');
}

http.setResponseCallback(http.expectedStatuses(200));

export const options = {
    discardResponseBodies: true,
    scenarios: {
        dashboard: {
            executor: 'constant-arrival-rate',
            rate: 20,
            timeUnit: '1s',
            duration: '30s',
            preAllocatedVUs: 2,
            gracefulStop: '0s',
        },
    },
    thresholds: {
        http_req_duration: ['p(95)<150'],
        // 570 successful requests over 30 seconds is 19 successful requests/s.
        'http_reqs{expected_response:true}': ['count>=570'],
        http_req_failed: ['rate<0.01'],
    },
};

export default function () {
    http.get(target + '/', { redirects: 0, timeout: '1s' });
}
