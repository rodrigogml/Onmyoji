<?php

declare(strict_types=1);

$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];
if ($path === '/') {
    header('Location: /setup.php');
    return true;
}
if ($path === '/setup.php') {
    require __DIR__ . '/public/setup.php';
    return true;
}
if (in_array($path, ['/assets/app.css', '/assets/setup.css', '/assets/setup.js', '/assets/portal-notifications.css', '/assets/portal-notifications.js'], true)) {
    return false;
}

http_response_code(404);
return true;
