const API_BASE = 'api';

function runningFromFile() {
    return window.location.protocol === 'file:';
}

async function apiCall(endpoint, method = 'GET', data = null) {
    if (runningFromFile()) {
        return { success: false, message: 'Please start the Python server, then open http://localhost:8000 instead of this file.' };
    }
    const options = {
        method,
        headers: {
            'Content-Type': 'application/json'
        }
    };
    if (data) {
        options.body = JSON.stringify(data);
    }

    try {
        const response = await fetch(`${API_BASE}/${endpoint}`, options);
        return await response.json();
    } catch (error) {
        console.error('API Error:', error);
        return { success: false, message: 'Network error' };
    }
}

function checkAuth() {
    // Simple check if user is logged in (can be enhanced)
    const user = JSON.parse(localStorage.getItem('user'));
    if (!user) {
        window.location.href = 'login.html';
    }
    return user;
}

function logout() {
    apiCall('auth?action=logout', 'POST').then(() => {
        localStorage.removeItem('user');
        window.location.href = 'login.html';
    });
}
