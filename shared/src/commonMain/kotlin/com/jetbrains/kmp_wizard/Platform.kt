package com.jetbrains.kmp_wizard

interface Platform {
    val name: String
}

expect fun getPlatform(): Platform