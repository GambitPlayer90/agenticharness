// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

// Benign local navigation fixture; not an audit challenge.
contract Counter {
    uint256 public count;
    function increment() external { ++count; }
    function value() external view returns (uint256) { return count; }
}
